"""Núcleo contable: pólizas con partida doble, periodos cerrados, reversiones y bitácora.

Reglas:
- Una póliza siempre cuadra (cargos = abonos) y nunca se modifica ni se borra.
- Corregir = póliza de reversión (mismas cuentas, cargos y abonos invertidos).
- Ningún movimiento manual puede caer en un mes cerrado. Los automáticos (pagos de membresía
  registrados por la coach con fecha atrasada) se mueven al primer día abierto.
"""
import calendar
import contextvars
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q, Sum

from apps.accounts.services import ServiceError
from apps.common import today

from .models import AuditLog, FinancialPeriod, JournalEntry, JournalLine, LedgerAccount

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

# IP de la petición actual (la pone la autenticación de la API) para la bitácora.
current_ip: contextvars.ContextVar[str | None] = contextvars.ContextVar("finance_ip", default=None)


def q(x) -> Decimal:
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def month_start(d: date) -> date:
    return d.replace(day=1)


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def month_name(d: date) -> str:
    return f"{MONTHS[d.month - 1]} {d.year}"


def acct(key: str) -> LedgerAccount:
    try:
        return LedgerAccount.objects.get(system_key=key)
    except LedgerAccount.DoesNotExist:
        raise ServiceError(f"Falta la cuenta contable del sistema '{key}'. Corre las migraciones.", "missing_account", 500)


# ---------------- Periodos ----------------

def is_closed(d: date) -> bool:
    return FinancialPeriod.objects.filter(year=d.year, month=d.month, closed=True).exists()


def ensure_open(d: date):
    if is_closed(d):
        raise ServiceError(
            f"El periodo de {month_name(d)} está cerrado. Usa una fecha de un periodo abierto.", "period_closed", 409
        )


def first_open_on_or_after(d: date) -> date:
    closed = set(FinancialPeriod.objects.filter(closed=True).values_list("year", "month"))
    while (d.year, d.month) in closed:
        d = month_end(d) + timedelta(days=1)
    return d


# ---------------- Pólizas ----------------

Line = tuple[LedgerAccount, Decimal, Decimal]  # (cuenta, cargo, abono)


def post(
    *,
    on: date,
    memo: str,
    source: str,
    source_id: int | None,
    lines: list[Line],
    cash_flow: str = "",
    user=None,
    key: str | None = None,
    shift_if_closed: bool = False,
    reversal_of: JournalEntry | None = None,
) -> JournalEntry:
    clean = [(a, q(d or 0), q(c or 0)) for a, d, c in lines if q(d or 0) or q(c or 0)]
    for a, d, c in clean:
        if d < 0 or c < 0 or (d and c):
            raise ServiceError("Renglón de póliza inválido.")
    debit = sum((d for _, d, _ in clean), ZERO)
    credit = sum((c for _, _, c in clean), ZERO)
    if debit != credit or debit <= 0:
        raise ServiceError(f"La póliza no cuadra (cargos {debit} ≠ abonos {credit}).", "unbalanced", 500)
    if key and JournalEntry.objects.filter(idempotency_key=key).exists():
        return JournalEntry.objects.get(idempotency_key=key)
    on = first_open_on_or_after(on) if shift_if_closed else on
    if not shift_if_closed:
        ensure_open(on)
    entry = JournalEntry.objects.create(
        date=on,
        memo=memo[:200],
        source=source,
        source_id=source_id,
        cash_flow=cash_flow,
        created_by=user,
        idempotency_key=key,
        reversal_of=reversal_of,
    )
    JournalLine.objects.bulk_create([JournalLine(entry=entry, account=a, debit=d, credit=c) for a, d, c in clean])
    return entry


def reverse(entry: JournalEntry, *, user=None, memo: str = "") -> JournalEntry:
    """Póliza espejo. Misma fecha si el periodo sigue abierto; si no, el primer día abierto desde hoy."""
    existing = JournalEntry.objects.filter(reversal_of=entry).first()
    if existing:
        return existing
    on = entry.date if not is_closed(entry.date) else first_open_on_or_after(max(today(), entry.date))
    lines = [(ln.account, ln.credit, ln.debit) for ln in entry.lines.select_related("account")]
    return post(
        on=on,
        memo=memo or f"Reversión de: {entry.memo}",
        source=JournalEntry.Source.REVERSAL,
        source_id=entry.id,
        lines=lines,
        cash_flow=entry.cash_flow,
        user=user,
        shift_if_closed=True,
        reversal_of=entry,
    )


def reverse_source(source: str, source_id: int, *, user=None, memo: str = "") -> int:
    n = 0
    for e in JournalEntry.objects.filter(source=source, source_id=source_id, reversed_by__isnull=True):
        reverse(e, user=user, memo=memo)
        n += 1
    return n


def balance(account: LedgerAccount, *, upto: date | None = None, before: date | None = None) -> Decimal:
    """Saldo deudor (cargos − abonos) a una fecha."""
    qs = JournalLine.objects.filter(account=account)
    if upto:
        qs = qs.filter(entry__date__lte=upto)
    if before:
        qs = qs.filter(entry__date__lt=before)
    s = qs.aggregate(d=Sum("debit"), c=Sum("credit"))
    return q((s["d"] or 0) - (s["c"] or 0))


# ---------------- Devengación ----------------

def split_by_month(amount: Decimal, start: date, end: date | None) -> list[tuple[date, Decimal]]:
    """Reparte un importe por días entre los meses de [start, end] (ambos incluidos).

    Una membresía anual de $6,000 pagada hoy se reconoce mes a mes conforme se presta el servicio.
    """
    amount = q(amount)
    if not end or end <= start:
        return [(start, amount)]
    total_days = (end - start).days + 1
    out: list[tuple[date, Decimal]] = []
    cursor, assigned = start, ZERO
    while cursor <= end:
        seg_end = min(month_end(cursor), end)
        days = (seg_end - cursor).days + 1
        part = q(amount * days / total_days)
        out.append((cursor, part))
        assigned += part
        cursor = seg_end + timedelta(days=1)
    # El redondeo se absorbe en el último mes para que la suma sea exacta.
    last_d, last_a = out[-1]
    out[-1] = (last_d, last_a + (amount - assigned))
    return [(d, a) for d, a in out if a]


# ---------------- Bitácora ----------------

def audit(user, action: str, obj, summary: str, data: dict | None = None):
    AuditLog.objects.create(
        user=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        model=obj.__class__.__name__ if obj is not None else "",
        object_id=getattr(obj, "pk", None),
        summary=summary[:300],
        data={k: (str(v) if v is not None and not isinstance(v, (int, bool, str, list, dict)) else v) for k, v in (data or {}).items()},
        ip=current_ip.get(),
    )


def lines_for(source: str, source_id: int):
    return JournalLine.objects.filter(
        Q(entry__source=source, entry__source_id=source_id)
        | Q(entry__source=JournalEntry.Source.REVERSAL, entry__reversal_of__source=source, entry__reversal_of__source_id=source_id)
    )
