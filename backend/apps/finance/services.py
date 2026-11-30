"""Reglas de negocio de Finanzas. La API solo valida y llama aquí.

Cada documento (ingreso, egreso, cobro, pago, activo, movimiento de caja) genera sus pólizas
en el libro diario; los reportes se calculan solo con esas pólizas, así nada se captura dos veces.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.accounts.services import ServiceError, get_profile
from apps.common import add_months, today

from . import ledger
from .ledger import ZERO, acct, audit, month_end, month_start, q
from .models import (
    Attachment,
    BalanceCheck,
    Budget,
    BudgetItem,
    CashMovement,
    DepreciationEntry,
    DocStatus,
    Expense,
    FinanceSettings,
    FinancialPeriod,
    FixedAsset,
    Income,
    JournalEntry,
    LedgerAccount,
    MoneyAccount,
    Payable,
    PayablePayment,
    Receivable,
    ReceivablePayment,
    RecurringExpense,
)

User = get_user_model()
S = JournalEntry.Source
L = LedgerAccount.Line

# ---------------- Acceso ----------------


def finance_email() -> str:
    return (getattr(settings, "FINANCE_EMAIL", "") or "").strip().lower()


def can_access(user) -> bool:
    """Solo la cuenta cuyo correo es EXACTAMENTE settings.FINANCE_EMAIL (y es coach/admin)."""
    if not user or not user.is_authenticated:
        return False
    email = finance_email()
    if not email:
        return False
    mine = (user.email or user.get_username() or "").strip().lower()
    return mine == email and get_profile(user).role in ("coach", "admin")


# ---------------- Flujo de efectivo: clasificación ----------------

CASH_FLOW_SECTIONS = [
    (
        "operating",
        "Actividades de operación",
        [
            ("op_memberships", "Cobros de mensualidades"),
            ("op_signups", "Cobros de inscripciones"),
            ("op_sales", "Cobros por ventas y servicios"),
            ("op_payroll", "Pagos de nómina"),
            ("op_rent", "Pagos de renta"),
            ("op_services", "Pagos de servicios"),
            ("op_suppliers", "Pagos a proveedores"),
            ("op_other", "Otros cobros y pagos operativos"),
        ],
    ),
    (
        "investing",
        "Actividades de inversión",
        [
            ("inv_machinery", "Compra de maquinaria"),
            ("inv_equipment", "Compra de equipos"),
            ("inv_remodel", "Remodelaciones capitalizables"),
            ("inv_assets", "Adquisición de otros activos"),
            ("inv_sale", "Venta de activos"),
        ],
    ),
    (
        "financing",
        "Actividades de financiamiento",
        [
            ("fin_loan_in", "Préstamos recibidos"),
            ("fin_loan_out", "Pago de capital de préstamos"),
            ("fin_contribution", "Aportaciones de socios"),
            ("fin_withdrawal", "Retiros de propietarios"),
            ("fin_distribution", "Distribución de utilidades"),
        ],
    ),
]
NON_FLOW = {"opening", "transfer", ""}


def income_flow(line: str) -> str:
    return {L.MEMBERSHIPS: "op_memberships", L.SIGNUPS: "op_signups", L.SERVICES: "op_sales", L.SALES: "op_sales"}.get(
        line, "op_other"
    )


def expense_flow(line: str) -> str:
    if line == L.PAYROLL:
        return "op_payroll"
    if line == L.RENT:
        return "op_rent"
    if line == L.UTILITIES:
        return "op_services"
    if line in (L.COGS, L.DIRECT_COSTS, L.MAINTENANCE, L.ADVERTISING, L.ADMIN, L.OTHER_OPEX):
        return "op_suppliers"
    return "op_other"


ASSET_FLOW = {
    FixedAsset.Category.MACHINE: "inv_machinery",
    FixedAsset.Category.EQUIPMENT: "inv_equipment",
    FixedAsset.Category.FACILITIES: "inv_remodel",
    FixedAsset.Category.FURNITURE: "inv_assets",
    FixedAsset.Category.COMPUTER: "inv_assets",
}

INCOME_LINES = {L.MEMBERSHIPS, L.SIGNUPS, L.SERVICES, L.SALES, L.OTHER_INCOME, L.INTEREST_INCOME, L.OTHER_FINANCIAL}
EXPENSE_LINES = {
    L.COGS, L.DIRECT_COSTS, L.RENT, L.PAYROLL, L.UTILITIES, L.MAINTENANCE, L.ADVERTISING, L.ADMIN,
    L.OTHER_OPEX, L.INTEREST_EXPENSE, L.OTHER_FINANCIAL, L.TAXES,
}

# ---------------- Utilidades ----------------


def _positive(amount, what="El importe") -> Decimal:
    a = q(amount)
    if a <= 0:
        raise ServiceError(f"{what} debe ser mayor a 0.")
    return a


def _not_future(d: date | None, what: str):
    if d and d > today():
        raise ServiceError(f"{what} no puede ser futura: registra el movimiento cuando ocurra.")


def _money(account_id: int | None, required: bool = True) -> MoneyAccount | None:
    if not account_id:
        if required:
            raise ServiceError("Elige la cuenta de caja o banco.")
        return None
    m = MoneyAccount.objects.filter(id=account_id).select_related("ledger").first()
    if not m:
        raise ServiceError("Esa cuenta de caja o banco no existe.")
    if not m.active:
        raise ServiceError(f"La cuenta «{m.name}» está desactivada.")
    return m


def _category(category_id: int, type_: str) -> LedgerAccount:
    c = LedgerAccount.objects.filter(id=category_id, type=type_, is_category=True).first()
    if not c:
        raise ServiceError("Elige una categoría válida.")
    if not c.active:
        raise ServiceError(f"La categoría «{c.name}» está desactivada.")
    return c


def _replay(model, key: str | None):
    """Idempotencia: si ya se registró con esta llave, devuelve lo mismo y no duplica."""
    return model.objects.filter(idempotency_key=key).first() if key else None


def _attachment(attachment_id: int | None) -> Attachment | None:
    return Attachment.objects.filter(id=attachment_id).first() if attachment_id else None


def default_account_for(method: str) -> MoneyAccount | None:
    s = FinanceSettings.load()
    acc = {"cash": s.cash_account, "transfer": s.transfer_account, "card": s.card_account}.get(method, s.other_account)
    acc = acc or s.cash_account
    if acc is None:
        acc = MoneyAccount.objects.filter(active=True).order_by("id").first()
    return acc


# ---------------- Catálogo / categorías ----------------

LINE_FOR_TYPE = {
    "income": [L.MEMBERSHIPS, L.SIGNUPS, L.SERVICES, L.SALES, L.OTHER_INCOME, L.INTEREST_INCOME, L.OTHER_FINANCIAL],
    "expense": [
        L.COGS, L.DIRECT_COSTS, L.RENT, L.PAYROLL, L.UTILITIES, L.MAINTENANCE, L.ADVERTISING, L.ADMIN,
        L.OTHER_OPEX, L.INTEREST_EXPENSE, L.OTHER_FINANCIAL, L.TAXES,
    ],
}


def _next_code(prefix: str) -> str:
    codes = LedgerAccount.objects.filter(code__startswith=prefix).values_list("code", flat=True)
    nums = [int(c) for c in codes if c.isdigit()]
    return str(max(nums) + 1 if nums else int(prefix + "01"))


@transaction.atomic
def save_category(*, user, category_id: int | None, name: str, type_: str, line: str, classification: str, active: bool):
    name = name.strip()
    if not name:
        raise ServiceError("Escribe el nombre de la categoría.")
    if type_ not in LINE_FOR_TYPE or line not in LINE_FOR_TYPE[type_]:
        raise ServiceError("Elige en qué renglón del estado de resultados va la categoría.")
    if type_ == "expense" and classification not in ("fixed", "variable"):
        raise ServiceError("Indica si el gasto es fijo o variable.")
    if type_ == "income":
        classification = ""
    if category_id:
        c = LedgerAccount.objects.filter(id=category_id, is_category=True).first()
        if not c:
            raise ServiceError("Esa categoría no existe.")
        if c.type != type_:
            raise ServiceError("No se puede cambiar una categoría de ingreso a egreso.")
        before = {"name": c.name, "line": c.line, "classification": c.classification, "active": c.active}
        c.name, c.line, c.classification, c.active = name, line, classification, active
        c.save()
        audit(user, "update", c, f"Categoría editada: {c.name}", {"antes": before})
        return c
    prefix = "49" if type_ == "income" else "69"
    c = LedgerAccount.objects.create(
        code=_next_code(prefix), name=name, type=type_, line=line, classification=classification,
        is_category=True, active=active,
    )
    audit(user, "create", c, f"Categoría creada: {c.name}")
    return c


# ---------------- Ingresos ----------------


def _post_income(inc: Income, *, user, shift: bool):
    """Reconoce el ingreso por periodos (devengado) y, si se cobró, registra la entrada de dinero.

    - Parte devengada antes del cobro: Cuentas por cobrar → Ingreso; al cobrar se salda la CxC.
    - Parte devengada el mismo día del cobro: Caja → Ingreso.
    - Parte que se devenga después del cobro: Caja → Anticipos de clientes → Ingreso (mes a mes).
    """
    cat = inc.category
    ar, deferred = acct("receivable"), acct("deferred")
    portions = ledger.split_by_month(inc.amount, inc.recognized_on, inc.service_end)
    memo = f"{inc.concept}" + (f" · {inc.customer_name}" if inc.customer_name else "")
    if inc.collected_on:
        cash_lines = [(inc.money_account.ledger, inc.amount, ZERO)]
        for d, amt in portions:
            if d == inc.collected_on:
                cash_lines.append((cat, ZERO, amt))
            elif d < inc.collected_on:
                ledger.post(on=d, memo=f"Devengo: {memo}", source=S.INCOME, source_id=inc.id,
                            lines=[(ar, amt, ZERO), (cat, ZERO, amt)], user=user, shift_if_closed=shift)
                cash_lines.append((ar, ZERO, amt))
            else:
                cash_lines.append((deferred, ZERO, amt))
                ledger.post(on=d, memo=f"Devengo: {memo}", source=S.INCOME, source_id=inc.id,
                            lines=[(deferred, amt, ZERO), (cat, ZERO, amt)], user=user, shift_if_closed=shift)
        ledger.post(on=inc.collected_on, memo=f"Cobro: {memo}", source=S.INCOME, source_id=inc.id,
                    lines=cash_lines, cash_flow=income_flow(cat.line), user=user, shift_if_closed=shift)
    else:
        for d, amt in portions:
            ledger.post(on=d, memo=f"Devengo: {memo}", source=S.INCOME, source_id=inc.id,
                        lines=[(ar, amt, ZERO), (cat, ZERO, amt)], user=user, shift_if_closed=shift)
        due = inc.due_on or inc.recognized_on + timedelta(days=FinanceSettings.load().receivable_days)
        Receivable.objects.create(
            income=inc, customer=inc.customer, customer_name=inc.customer_name, concept=inc.concept,
            original_amount=inc.amount, issued_on=inc.recognized_on, due_on=due,
        )


@transaction.atomic
def create_income(
    *, user, concept: str, category_id: int, amount, recognized_on: date, service_end: date | None = None,
    collected_on: date | None = None, due_on: date | None = None, customer_id: int | None = None,
    customer_name: str = "", method: str = "", money_account_id: int | None = None, reference: str = "",
    description: str = "", attachment_id: int | None = None, idempotency_key: str | None = None,
) -> Income:
    if (prev := _replay(Income, idempotency_key)):
        return prev
    concept = concept.strip()
    if not concept:
        raise ServiceError("Escribe el concepto.")
    amount = _positive(amount)
    cat = _category(category_id, "income")
    if service_end and service_end < recognized_on:
        raise ServiceError("El fin del servicio no puede ser antes del inicio.")
    _not_future(collected_on, "La fecha de cobro")
    money = None
    if collected_on:
        if not method:
            raise ServiceError("Indica el método de pago.")
        money = _money(money_account_id) if money_account_id else default_account_for(method)
        if money is None:
            raise ServiceError("Da de alta una caja o banco antes de registrar cobros.")
    customer = User.objects.filter(id=customer_id).first() if customer_id else None
    if customer and not customer_name:
        customer_name = get_profile(customer).full_name
    inc = Income.objects.create(
        concept=concept, category=cat, amount=amount, recognized_on=recognized_on, service_end=service_end,
        collected_on=collected_on, due_on=due_on, customer=customer, customer_name=customer_name.strip(),
        method=method, money_account=money, reference=reference.strip(), description=description.strip(),
        attachment=_attachment(attachment_id), registered_by=user, idempotency_key=idempotency_key,
    )
    _post_income(inc, user=user, shift=False)
    audit(user, "create", inc, f"Ingreso {inc.concept} por {amount}", {"categoria": cat.name, "cobrado": collected_on})
    return inc


@transaction.atomic
def update_income_info(inc: Income, *, user, concept: str, reference: str, description: str,
                       customer_name: str, attachment_id: int | None) -> Income:
    """Solo datos descriptivos: los importes, fechas y cuentas se corrigen cancelando y registrando de nuevo."""
    before = {"concepto": inc.concept, "referencia": inc.reference, "descripcion": inc.description}
    inc.concept = concept.strip() or inc.concept
    inc.reference, inc.description = reference.strip(), description.strip()
    inc.customer_name = customer_name.strip() or inc.customer_name
    if attachment_id is not None:
        inc.attachment = _attachment(attachment_id)
    inc.save()
    if hasattr(inc, "receivable"):
        Receivable.objects.filter(id=inc.receivable.id).update(concept=inc.concept, customer_name=inc.customer_name)
    audit(user, "update", inc, f"Ingreso editado: {inc.concept}", {"antes": before})
    return inc


@transaction.atomic
def cancel_income(inc: Income, *, user, reason: str) -> Income:
    reason = reason.strip()
    if not reason:
        raise ServiceError("Escribe el motivo de la cancelación.")
    if inc.status == DocStatus.CANCELLED:
        return inc
    if inc.payment_id:
        raise ServiceError("Este ingreso viene de un pago de membresía: corrígelo desde la ficha del miembro.")
    rec = getattr(inc, "receivable", None)
    if rec and rec.payments.filter(status=DocStatus.ACTIVE).exists():
        raise ServiceError("Esta cuenta por cobrar tiene abonos o descuentos: cancélalos primero.")
    ledger.reverse_source(S.INCOME, inc.id, user=user, memo=f"Cancelación: {inc.concept}")
    if rec:
        ledger.reverse_source(S.RECEIVABLE_CANCEL, rec.id, user=user)
        rec.status, rec.cancel_reason = Receivable.Status.CANCELLED, reason
        rec.save()
    inc.status, inc.cancel_reason = DocStatus.CANCELLED, reason
    inc.save()
    audit(user, "cancel", inc, f"Ingreso cancelado: {inc.concept}", {"motivo": reason})
    return inc


# ---------------- Integración con membresías ----------------


def _membership_category(payment) -> LedgerAccount:
    from apps.memberships.models import Payment

    earlier = Payment.objects.filter(member=payment.member).exclude(id=payment.id).filter(paid_at__lte=payment.paid_at).exists()
    return acct("inc_renewals" if earlier else "inc_memberships")


@transaction.atomic
def on_membership_payment(payment, service_start: date, service_end: date):
    """Un pago registrado en la ficha del miembro se refleja aquí sin capturarlo otra vez.

    Si el miembro tenía una cuenta por cobrar de membresía abierta, el pago la abona primero
    (no se reconoce otra vez el ingreso). Lo que sobre es ingreso nuevo, devengado durante
    el periodo de servicio [service_start, service_end).
    """
    if Income.objects.filter(payment_ref=payment.id).exists() or ReceivablePayment.objects.filter(
        membership_payment_ref=payment.id
    ).exists():
        return  # ya registrado (idempotente)
    method = payment.method if payment.method in ("cash", "transfer", "card") else "other"
    money = default_account_for(method)
    if money is None:
        return  # sin cajas configuradas: el pago de membresía nunca debe fallar por Finanzas
    remaining = q(payment.amount_mxn)
    name = get_profile(payment.member).full_name
    open_recs = (
        Receivable.objects.select_for_update()
        .filter(customer=payment.member, status__in=[Receivable.Status.PENDING, Receivable.Status.PARTIAL],
                income__category__line__in=[L.MEMBERSHIPS, L.SIGNUPS])
        .order_by("due_on", "id")
    )
    for rec in open_recs:
        if remaining <= 0:
            break
        take = min(receivable_balance(rec), remaining)
        if take <= 0:
            continue
        _apply_receivable_payment(
            rec, amount=take, on=payment.paid_at, kind=ReceivablePayment.Kind.PAYMENT, method=method, money=money,
            reference=f"Pago de membresía #{payment.id}", notes=payment.note, user=payment.registered_by,
            key=f"mp:{payment.id}:r{rec.id}", membership_payment_ref=payment.id, shift=True,
        )
        remaining -= take
    if remaining <= 0:
        return
    end_inclusive = service_end - timedelta(days=1) if service_end > service_start else service_start
    inc = Income.objects.create(
        concept=f"{payment.membership.plan.name}", category=_membership_category(payment), amount=remaining,
        recognized_on=service_start, service_end=end_inclusive if end_inclusive > service_start else None,
        collected_on=payment.paid_at, customer=payment.member, customer_name=name, method=method,
        money_account=money, reference=f"Pago de membresía #{payment.id}", description=payment.note,
        payment=payment, payment_ref=payment.id, registered_by=payment.registered_by,
    )
    _post_income(inc, user=payment.registered_by, shift=True)
    audit(payment.registered_by, "create", inc, f"Ingreso automático por pago de membresía de {name}")


@transaction.atomic
def on_membership_payment_deleted(payment_id: int, user=None):
    """La coach borró un pago por error: se revierte en Finanzas (nada se borra del libro)."""
    for inc in Income.objects.filter(payment_ref=payment_id, status=DocStatus.ACTIVE):
        rec = getattr(inc, "receivable", None)
        if rec:
            continue
        ledger.reverse_source(S.INCOME, inc.id, user=user, memo=f"Pago de membresía #{payment_id} eliminado")
        inc.status, inc.cancel_reason = DocStatus.CANCELLED, "Pago de membresía eliminado"
        inc.save()
        audit(user, "cancel", inc, f"Ingreso cancelado: se eliminó el pago de membresía #{payment_id}")
    for p in ReceivablePayment.objects.filter(membership_payment_ref=payment_id, status=DocStatus.ACTIVE):
        _cancel_receivable_payment(p, user=user, reason="Pago de membresía eliminado")


def sync_membership_payments(user=None) -> int:
    """Importa pagos de membresía que existían antes del módulo (idempotente)."""
    from apps.memberships.models import Payment

    done = set(Income.objects.exclude(payment_ref=None).values_list("payment_ref", flat=True))
    done |= set(ReceivablePayment.objects.exclude(membership_payment_ref=None).values_list("membership_payment_ref", flat=True))
    n = 0
    for p in Payment.objects.exclude(id__in=done).select_related("membership__plan", "member").order_by("paid_at", "id"):
        start, end = payment_service_period(p)
        on_membership_payment(p, start, end)
        n += 1
    if n:
        audit(user, "sync", None, f"Se importaron {n} pagos de membresía existentes")
    return n


def payment_service_period(p) -> tuple[date, date]:
    """Periodo que cubre un pago: guardado al registrarlo o, para pagos viejos, estimado por el plan."""
    if getattr(p, "service_start", None) and getattr(p, "service_end", None):
        return p.service_start, p.service_end
    m = p.membership
    months = m.plan.duration_months
    start = max(m.start_date, p.paid_at) if m.start_date <= p.paid_at else m.start_date
    end = add_months(start, months)
    if end > m.end_date and m.end_date > start:
        end = m.end_date
    return start, end


# ---------------- Cuentas por cobrar ----------------


def receivable_paid(rec: Receivable) -> tuple[Decimal, Decimal]:
    agg = rec.payments.filter(status=DocStatus.ACTIVE).values("kind").annotate(t=Sum("amount"))
    by = {r["kind"]: q(r["t"]) for r in agg}
    return by.get("payment", ZERO), by.get("discount", ZERO)


def receivable_balance(rec: Receivable) -> Decimal:
    if rec.status == Receivable.Status.CANCELLED:
        return ZERO
    paid, disc = receivable_paid(rec)
    return q(rec.original_amount - paid - disc)


def _refresh_receivable(rec: Receivable):
    if rec.status == Receivable.Status.CANCELLED:
        return
    paid, disc = receivable_paid(rec)
    bal = rec.original_amount - paid - disc
    rec.status = (
        Receivable.Status.PAID if bal <= 0 else Receivable.Status.PARTIAL if paid + disc > 0 else Receivable.Status.PENDING
    )
    rec.save(update_fields=["status", "updated_at"])


def _apply_receivable_payment(rec, *, amount, on, kind, method, money, reference, notes, user, key,
                              membership_payment_ref=None, shift=False) -> ReceivablePayment:
    p = ReceivablePayment.objects.create(
        receivable=rec, kind=kind, amount=amount, date=on, method=method if kind == "payment" else "",
        money_account=money if kind == "payment" else None, reference=reference, notes=notes,
        membership_payment_ref=membership_payment_ref, registered_by=user, idempotency_key=key,
    )
    ar = acct("receivable")
    if kind == ReceivablePayment.Kind.PAYMENT:
        lines = [(money.ledger, amount, ZERO), (ar, ZERO, amount)]
        flow = income_flow(rec.income.category.line)
        memo = f"Abono: {rec.concept} · {rec.customer_name}"
    else:
        lines = [(acct("discounts"), amount, ZERO), (ar, ZERO, amount)]
        flow = ""
        memo = f"Descuento: {rec.concept} · {rec.customer_name}"
    ledger.post(on=on, memo=memo, source=S.RECEIVABLE_PAYMENT, source_id=p.id, lines=lines, cash_flow=flow,
                user=user, shift_if_closed=shift)
    _refresh_receivable(rec)
    return p


@transaction.atomic
def add_receivable_payment(rec: Receivable, *, user, amount, on: date, kind: str = "payment", method: str = "",
                           money_account_id: int | None = None, reference: str = "", notes: str = "",
                           idempotency_key: str | None = None) -> ReceivablePayment:
    if (prev := _replay(ReceivablePayment, idempotency_key)):
        return prev
    rec = Receivable.objects.select_for_update().get(id=rec.id)
    if rec.status == Receivable.Status.CANCELLED:
        raise ServiceError("La cuenta está cancelada.")
    amount = _positive(amount)
    bal = receivable_balance(rec)
    if amount > bal:
        raise ServiceError(f"El importe excede el saldo pendiente ({bal}).")
    _not_future(on, "La fecha del abono")
    money = None
    if kind == ReceivablePayment.Kind.PAYMENT:
        if not method:
            raise ServiceError("Indica el método de pago.")
        money = _money(money_account_id) if money_account_id else default_account_for(method)
        if money is None:
            raise ServiceError("Da de alta una caja o banco.")
    elif kind == ReceivablePayment.Kind.DISCOUNT:
        if not notes.strip():
            raise ServiceError("Escribe quién autorizó el descuento y por qué.")
    else:
        raise ServiceError("Tipo de movimiento inválido.")
    p = _apply_receivable_payment(rec, amount=amount, on=on, kind=kind, method=method, money=money,
                                  reference=reference.strip(), notes=notes.strip(), user=user, key=idempotency_key)
    audit(user, "create", p, f"{p.get_kind_display()} de {amount} a {rec.concept} ({rec.customer_name})")
    return p


def _cancel_receivable_payment(p: ReceivablePayment, *, user, reason: str):
    ledger.reverse_source(S.RECEIVABLE_PAYMENT, p.id, user=user, memo=f"Cancelación de abono: {reason}")
    p.status = DocStatus.CANCELLED
    p.notes = (p.notes + f" · Cancelado: {reason}")[:200]
    p.save()
    _refresh_receivable(p.receivable)
    audit(user, "cancel", p, f"Abono cancelado ({p.amount}) de {p.receivable.concept}", {"motivo": reason})


@transaction.atomic
def cancel_receivable_payment(p: ReceivablePayment, *, user, reason: str):
    if not reason.strip():
        raise ServiceError("Escribe el motivo.")
    if p.status == DocStatus.CANCELLED:
        return
    if p.membership_payment_ref:
        raise ServiceError("Este abono viene de un pago de membresía: corrígelo desde la ficha del miembro.")
    _cancel_receivable_payment(p, user=user, reason=reason.strip())


@transaction.atomic
def cancel_receivable(rec: Receivable, *, user, reason: str) -> Receivable:
    """Cancelación justificada del saldo: se registra como descuento/devolución (no se borra el ingreso)."""
    reason = reason.strip()
    if not reason:
        raise ServiceError("Escribe el motivo de la cancelación.")
    rec = Receivable.objects.select_for_update().get(id=rec.id)
    if rec.status == Receivable.Status.CANCELLED:
        return rec
    bal = receivable_balance(rec)
    if bal > 0:
        ledger.post(on=today(), memo=f"Cancelación de saldo: {rec.concept} · {reason}", source=S.RECEIVABLE_CANCEL,
                    source_id=rec.id, lines=[(acct("discounts"), bal, ZERO), (acct("receivable"), ZERO, bal)], user=user)
    rec.status, rec.cancel_reason = Receivable.Status.CANCELLED, reason
    rec.save()
    audit(user, "cancel", rec, f"Cuenta por cobrar cancelada: {rec.concept} (saldo {bal})", {"motivo": reason})
    return rec


# ---------------- Egresos ----------------


def _post_expense(exp: Expense, *, user):
    cat = exp.category
    ap, prepaid = acct("payable"), acct("prepaid")
    portions = ledger.split_by_month(exp.amount, exp.recognized_on, exp.service_end)
    memo = exp.concept + (f" · {exp.supplier}" if exp.supplier else "")
    if exp.paid_on:
        cash_lines = [(exp.money_account.ledger, ZERO, exp.amount)]
        for d, amt in portions:
            if d == exp.paid_on:
                cash_lines.append((cat, amt, ZERO))
            elif d < exp.paid_on:
                ledger.post(on=d, memo=f"Devengo: {memo}", source=S.EXPENSE, source_id=exp.id,
                            lines=[(cat, amt, ZERO), (ap, ZERO, amt)], user=user)
                cash_lines.append((ap, amt, ZERO))
            else:
                cash_lines.append((prepaid, amt, ZERO))
                ledger.post(on=d, memo=f"Devengo: {memo}", source=S.EXPENSE, source_id=exp.id,
                            lines=[(cat, amt, ZERO), (prepaid, ZERO, amt)], user=user)
        ledger.post(on=exp.paid_on, memo=f"Pago: {memo}", source=S.EXPENSE, source_id=exp.id, lines=cash_lines,
                    cash_flow=expense_flow(cat.line), user=user)
    else:
        for d, amt in portions:
            ledger.post(on=d, memo=f"Devengo: {memo}", source=S.EXPENSE, source_id=exp.id,
                        lines=[(cat, amt, ZERO), (ap, ZERO, amt)], user=user)
        Payable.objects.create(
            expense=exp, supplier=exp.supplier, concept=exp.concept, category=cat, original_amount=exp.amount,
            issued_on=exp.recognized_on, due_on=exp.due_on or exp.recognized_on,
        )


@transaction.atomic
def create_expense(
    *, user, concept: str, category_id: int, amount, recognized_on: date, service_end: date | None = None,
    paid_on: date | None = None, due_on: date | None = None, supplier: str = "", method: str = "",
    money_account_id: int | None = None, reference: str = "", notes: str = "", attachment_id: int | None = None,
    recurring: RecurringExpense | None = None, idempotency_key: str | None = None,
) -> Expense:
    if (prev := _replay(Expense, idempotency_key)):
        return prev
    concept = concept.strip()
    if not concept:
        raise ServiceError("Escribe el concepto.")
    amount = _positive(amount)
    cat = _category(category_id, "expense") if recurring is None else recurring.category
    if service_end and service_end < recognized_on:
        raise ServiceError("El fin del periodo no puede ser antes del inicio.")
    _not_future(paid_on, "La fecha de pago")
    money = None
    if paid_on:
        if not method:
            raise ServiceError("Indica el método de pago.")
        money = _money(money_account_id)
    exp = Expense.objects.create(
        concept=concept, category=cat, amount=amount, recognized_on=recognized_on, service_end=service_end,
        paid_on=paid_on, due_on=due_on, supplier=supplier.strip(), method=method, money_account=money,
        reference=reference.strip(), notes=notes.strip(), attachment=_attachment(attachment_id), recurring=recurring,
        registered_by=user, idempotency_key=idempotency_key,
    )
    _post_expense(exp, user=user)
    audit(user, "create", exp, f"Egreso {exp.concept} por {amount}", {"categoria": cat.name, "pagado": paid_on})
    return exp


@transaction.atomic
def update_expense_info(exp: Expense, *, user, concept: str, supplier: str, reference: str, notes: str,
                        due_on: date | None, attachment_id: int | None) -> Expense:
    before = {"concepto": exp.concept, "proveedor": exp.supplier, "vence": exp.due_on}
    exp.concept = concept.strip() or exp.concept
    exp.supplier, exp.reference, exp.notes = supplier.strip(), reference.strip(), notes.strip()
    if due_on:
        exp.due_on = due_on
    if attachment_id is not None:
        exp.attachment = _attachment(attachment_id)
    exp.save()
    pb = getattr(exp, "payable", None)
    if pb:
        pb.concept, pb.supplier = exp.concept, exp.supplier
        if due_on:
            pb.due_on = due_on
        pb.save()
    audit(user, "update", exp, f"Egreso editado: {exp.concept}", {"antes": before})
    return exp


@transaction.atomic
def cancel_expense(exp: Expense, *, user, reason: str) -> Expense:
    reason = reason.strip()
    if not reason:
        raise ServiceError("Escribe el motivo de la cancelación.")
    if exp.status == DocStatus.CANCELLED:
        return exp
    pb = getattr(exp, "payable", None)
    if pb and pb.payments.filter(status=DocStatus.ACTIVE).exists():
        raise ServiceError("Esta cuenta por pagar tiene pagos: cancélalos primero.")
    ledger.reverse_source(S.EXPENSE, exp.id, user=user, memo=f"Cancelación: {exp.concept}")
    if pb:
        pb.status, pb.cancel_reason = Payable.Status.CANCELLED, reason
        pb.save()
    exp.status, exp.cancel_reason = DocStatus.CANCELLED, reason
    exp.save()
    audit(user, "cancel", exp, f"Egreso cancelado: {exp.concept}", {"motivo": reason})
    return exp


# ---------------- Cuentas por pagar ----------------


def payable_paid(pb: Payable) -> Decimal:
    return q(pb.payments.filter(status=DocStatus.ACTIVE).aggregate(t=Sum("amount"))["t"] or 0)


def payable_balance(pb: Payable) -> Decimal:
    if pb.status == Payable.Status.CANCELLED:
        return ZERO
    return q(pb.original_amount - payable_paid(pb))


def _refresh_payable(pb: Payable):
    if pb.status == Payable.Status.CANCELLED:
        return
    paid = payable_paid(pb)
    pb.status = (
        Payable.Status.PAID if paid >= pb.original_amount else Payable.Status.PARTIAL if paid > 0 else Payable.Status.PENDING
    )
    pb.save(update_fields=["status", "updated_at"])


@transaction.atomic
def pay_payable(pb: Payable, *, user, amount, on: date, method: str, money_account_id: int, reference: str = "",
                notes: str = "", idempotency_key: str | None = None) -> PayablePayment:
    if (prev := _replay(PayablePayment, idempotency_key)):
        return prev
    pb = Payable.objects.select_for_update().get(id=pb.id)
    if pb.status == Payable.Status.CANCELLED:
        raise ServiceError("La obligación está cancelada.")
    amount = _positive(amount)
    bal = payable_balance(pb)
    if amount > bal:
        raise ServiceError(f"El importe excede el saldo pendiente ({bal}).")
    _not_future(on, "La fecha de pago")
    if not method:
        raise ServiceError("Indica el método de pago.")
    money = _money(money_account_id)
    p = PayablePayment.objects.create(payable=pb, amount=amount, date=on, method=method, money_account=money,
                                      reference=reference.strip(), notes=notes.strip(), registered_by=user,
                                      idempotency_key=idempotency_key)
    if pb.asset_id:
        flow = ASSET_FLOW.get(pb.asset.category, "inv_assets")
    else:
        flow = expense_flow(pb.category.line if pb.category else "")
    ledger.post(on=on, memo=f"Pago: {pb.concept}" + (f" · {pb.supplier}" if pb.supplier else ""),
                source=S.PAYABLE_PAYMENT, source_id=p.id,
                lines=[(acct("payable"), amount, ZERO), (money.ledger, ZERO, amount)], cash_flow=flow, user=user)
    _refresh_payable(pb)
    if pb.expense_id and pb.status == Payable.Status.PAID:
        Expense.objects.filter(id=pb.expense_id).update(paid_on=on, method=method, money_account=money)
    audit(user, "create", p, f"Pago de {amount} a {pb.concept}")
    return p


@transaction.atomic
def cancel_payable_payment(p: PayablePayment, *, user, reason: str):
    if not reason.strip():
        raise ServiceError("Escribe el motivo.")
    if p.status == DocStatus.CANCELLED:
        return
    ledger.reverse_source(S.PAYABLE_PAYMENT, p.id, user=user, memo=f"Cancelación de pago: {reason}")
    p.status = DocStatus.CANCELLED
    p.notes = (p.notes + f" · Cancelado: {reason}")[:200]
    p.save()
    _refresh_payable(p.payable)
    if p.payable.expense_id:
        Expense.objects.filter(id=p.payable.expense_id).update(paid_on=None)
    audit(user, "cancel", p, f"Pago cancelado ({p.amount}) de {p.payable.concept}", {"motivo": reason})


# ---------------- Gastos recurrentes ----------------

STEP_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


def occurrences(rec: RecurringExpense, start: date, end: date) -> list[date]:
    out, i = [], 0
    while True:
        d = rec.start_date + timedelta(weeks=i) if rec.frequency == "weekly" else add_months(rec.start_date, i * STEP_MONTHS[rec.frequency])
        if d > end or (rec.end_date and d > rec.end_date):
            return out
        if d >= start:
            out.append(d)
        i += 1
        if i > 5000:
            return out


@transaction.atomic
def save_recurring(*, user, recurring_id: int | None, concept: str, category_id: int, amount, supplier: str,
                   frequency: str, start_date: date, end_date: date | None, notes: str, active: bool) -> RecurringExpense:
    if frequency not in RecurringExpense.Frequency.values:
        raise ServiceError("Elige la periodicidad.")
    if not concept.strip():
        raise ServiceError("Escribe el concepto.")
    if end_date and end_date < start_date:
        raise ServiceError("La fecha final no puede ser antes del inicio.")
    data = dict(concept=concept.strip(), category=_category(category_id, "expense"), amount=_positive(amount),
                supplier=supplier.strip(), frequency=frequency, start_date=start_date, end_date=end_date,
                notes=notes.strip(), active=active)
    if recurring_id:
        rec = RecurringExpense.objects.get(id=recurring_id)
        for k, v in data.items():
            setattr(rec, k, v)
        rec.save()
        audit(user, "update", rec, f"Gasto recurrente editado: {rec.concept}")
    else:
        rec = RecurringExpense.objects.create(**data)
        audit(user, "create", rec, f"Gasto recurrente creado: {rec.concept}")
    generate_recurring(user=user)
    return rec


def generate_recurring(upto: date | None = None, user=None) -> int:
    """Crea las obligaciones (cuentas por pagar) de los gastos recurrentes que ya tocan. Idempotente."""
    upto = upto or today()
    n = 0
    for rec in RecurringExpense.objects.filter(active=True, start_date__lte=upto).select_related("category"):
        done = set(rec.expenses.values_list("recognized_on", flat=True))
        for d in occurrences(rec, rec.start_date, upto):
            if d in done or ledger.is_closed(d):
                continue
            try:
                with transaction.atomic():
                    create_expense(user=user, concept=rec.concept, category_id=rec.category_id, amount=rec.amount,
                                   recognized_on=d, due_on=d, supplier=rec.supplier, notes=rec.notes, recurring=rec,
                                   idempotency_key=f"rec:{rec.id}:{d.isoformat()}")
                n += 1
            except IntegrityError:
                continue
    return n


# ---------------- Caja y bancos ----------------


@transaction.atomic
def create_money_account(*, user, name: str, kind: str, notes: str = "", opening_balance=None,
                         opening_date: date | None = None) -> MoneyAccount:
    if not name.strip():
        raise ServiceError("Escribe el nombre de la cuenta.")
    if kind not in MoneyAccount.Kind.values:
        raise ServiceError("Elige el tipo de cuenta.")
    led = LedgerAccount.objects.create(code=_next_code("11"), name=name.strip(), type="asset", line=L.CASH)
    m = MoneyAccount.objects.create(name=name.strip(), kind=kind, ledger=led, notes=notes.strip())
    audit(user, "create", m, f"Cuenta de caja/banco creada: {m.name}")
    if opening_balance and q(opening_balance) > 0:
        create_cash_movement(user=user, kind="opening", on=opening_date or today(), amount=opening_balance,
                             account_id=m.id, description="Saldo inicial")
    return m


@transaction.atomic
def update_money_account(m: MoneyAccount, *, user, name: str, notes: str, active: bool) -> MoneyAccount:
    if not active and money_balance(m) != 0:
        raise ServiceError("Para desactivar una cuenta su saldo debe ser 0 (transfiérelo a otra).")
    m.name, m.notes, m.active = name.strip() or m.name, notes.strip(), active
    m.save()
    m.ledger.name = m.name
    m.ledger.save(update_fields=["name", "updated_at"])
    audit(user, "update", m, f"Cuenta de caja/banco editada: {m.name}")
    return m


def money_balance(m: MoneyAccount, upto: date | None = None) -> Decimal:
    return ledger.balance(m.ledger, upto=upto)


CASH_KIND = CashMovement.Kind


@transaction.atomic
def create_cash_movement(*, user, kind: str, on: date, amount, account_id: int, to_account_id: int | None = None,
                         description: str = "", reference: str = "", idempotency_key: str | None = None) -> CashMovement:
    if (prev := _replay(CashMovement, idempotency_key)):
        return prev
    if kind not in CASH_KIND.values:
        raise ServiceError("Tipo de movimiento inválido.")
    amount = _positive(amount)
    _not_future(on, "La fecha")
    src = _money(account_id)
    dst = None
    if kind == CASH_KIND.TRANSFER:
        dst = _money(to_account_id)
        if dst.id == src.id:
            raise ServiceError("Elige dos cuentas distintas.")
    if kind in (CASH_KIND.ADJUSTMENT_IN, CASH_KIND.ADJUSTMENT_OUT) and not description.strip():
        raise ServiceError("Los ajustes deben llevar una justificación.")
    if kind == CASH_KIND.OPENING and CashMovement.objects.filter(account=src, kind=kind, status=DocStatus.ACTIVE).exists():
        raise ServiceError("Esta cuenta ya tiene saldo inicial. Cancélalo para registrar otro.")
    mv = CashMovement.objects.create(kind=kind, date=on, amount=amount, account=src, to_account=dst,
                                     description=description.strip(), reference=reference.strip(),
                                     registered_by=user, idempotency_key=idempotency_key)
    cash = src.ledger
    plan = {
        CASH_KIND.OPENING: ([(cash, amount, ZERO), (acct("opening"), ZERO, amount)], "opening"),
        CASH_KIND.TRANSFER: ([(dst.ledger if dst else cash, amount, ZERO), (cash, ZERO, amount)], "transfer"),
        CASH_KIND.ADJUSTMENT_IN: ([(cash, amount, ZERO), (acct("cash_diff"), ZERO, amount)], "op_other"),
        CASH_KIND.ADJUSTMENT_OUT: ([(acct("cash_diff"), amount, ZERO), (cash, ZERO, amount)], "op_other"),
        CASH_KIND.LOAN_IN: ([(cash, amount, ZERO), (acct("loans"), ZERO, amount)], "fin_loan_in"),
        CASH_KIND.LOAN_PAYMENT: ([(acct("loans"), amount, ZERO), (cash, ZERO, amount)], "fin_loan_out"),
        CASH_KIND.CONTRIBUTION: ([(cash, amount, ZERO), (acct("capital"), ZERO, amount)], "fin_contribution"),
        CASH_KIND.WITHDRAWAL: ([(acct("draws"), amount, ZERO), (cash, ZERO, amount)], "fin_withdrawal"),
        CASH_KIND.DISTRIBUTION: ([(acct("distributions"), amount, ZERO), (cash, ZERO, amount)], "fin_distribution"),
    }
    lines, flow = plan[kind]
    label = mv.get_kind_display()
    ledger.post(on=on, memo=f"{label}: {src.name}" + (f" → {dst.name}" if dst else "") + (f" · {mv.description}" if mv.description else ""),
                source=S.CASH, source_id=mv.id, lines=lines, cash_flow=flow, user=user)
    audit(user, "create", mv, f"{label} por {amount} en {src.name}")
    return mv


@transaction.atomic
def cancel_cash_movement(mv: CashMovement, *, user, reason: str) -> CashMovement:
    if not reason.strip():
        raise ServiceError("Escribe el motivo.")
    if mv.status == DocStatus.CANCELLED:
        return mv
    ledger.reverse_source(S.CASH, mv.id, user=user, memo=f"Cancelación: {mv.get_kind_display()} · {reason}")
    mv.status, mv.cancel_reason = DocStatus.CANCELLED, reason.strip()
    mv.save()
    audit(user, "cancel", mv, f"Movimiento cancelado: {mv.get_kind_display()} {mv.amount}", {"motivo": reason})
    return mv


@transaction.atomic
def create_balance_check(*, user, kind: str, account_id: int, on: date, actual_balance, notes: str = "",
                         adjust: bool = False) -> BalanceCheck:
    """Corte de caja / conciliación: compara el saldo del sistema con el real y, si se pide, ajusta."""
    if kind not in BalanceCheck.Kind.values:
        raise ServiceError("Tipo inválido.")
    _not_future(on, "La fecha")
    m = _money(account_id)
    book = money_balance(m, upto=on)
    actual = q(actual_balance)
    diff = q(actual - book)
    mv = None
    if adjust and diff != 0:
        if not notes.strip():
            raise ServiceError("Escribe la justificación del ajuste.")
        mv = create_cash_movement(
            user=user, kind="adjustment_in" if diff > 0 else "adjustment_out", on=on, amount=abs(diff),
            account_id=m.id, description=f"{BalanceCheck.Kind(kind).label}: {notes.strip()}",
        )
    chk = BalanceCheck.objects.create(kind=kind, account=m, date=on, book_balance=book, actual_balance=actual,
                                      difference=diff, notes=notes.strip(), adjustment=mv, registered_by=user)
    audit(user, "create", chk, f"{chk.get_kind_display()} de {m.name}: diferencia {diff}")
    return chk


# ---------------- Activos fijos y depreciación ----------------


def monthly_depreciation(a: FixedAsset) -> Decimal:
    return q((a.cost - a.residual_value) / a.useful_life_months)


def depreciation_schedule(a: FixedAsset) -> list[tuple[date, Decimal]]:
    """Línea recta: inicia el mes siguiente a la adquisición; el último mes absorbe el redondeo."""
    base = q(a.cost - a.residual_value)
    monthly = monthly_depreciation(a)
    start = month_start(add_months(month_start(a.acquired_on), 1))
    out, acc = [], ZERO
    for i in range(a.useful_life_months):
        amt = base - acc if i == a.useful_life_months - 1 else monthly
        if amt <= 0:
            break
        out.append((add_months(start, i), q(amt)))
        acc += amt
    return out


def accumulated_depreciation(a: FixedAsset, upto: date | None = None) -> Decimal:
    qs = a.depreciations.filter(reversed=False)
    if upto:
        qs = qs.filter(month__lte=upto)
    return q(qs.aggregate(t=Sum("amount"))["t"] or 0)


@transaction.atomic
def create_asset(*, user, name: str, category: str, acquired_on: date, cost, residual_value, useful_life_months: int,
                 funding: str, money_account_id: int | None = None, supplier: str = "", due_on: date | None = None,
                 notes: str = "", attachment_id: int | None = None, idempotency_key: str | None = None) -> FixedAsset:
    if (prev := _replay(FixedAsset, idempotency_key)):
        return prev
    if not name.strip():
        raise ServiceError("Escribe el nombre del activo.")
    if category not in FixedAsset.Category.values:
        raise ServiceError("Elige el tipo de activo.")
    cost = _positive(cost, "El valor de adquisición")
    residual = q(residual_value or 0)
    if residual < 0 or residual >= cost:
        raise ServiceError("El valor residual debe ser menor que el valor de adquisición.")
    if not useful_life_months or useful_life_months < 1:
        raise ServiceError("La vida útil debe ser de al menos 1 mes.")
    _not_future(acquired_on, "La fecha de adquisición")
    if funding not in FixedAsset.Funding.values:
        raise ServiceError("Indica cómo se pagó.")
    money = _money(money_account_id) if funding == "cash" else None
    a = FixedAsset.objects.create(
        name=name.strip(), category=category, acquired_on=acquired_on, cost=cost, residual_value=residual,
        useful_life_months=useful_life_months, funding=funding, money_account=money, supplier=supplier.strip(),
        due_on=due_on, notes=notes.strip(), attachment=_attachment(attachment_id), registered_by=user,
        idempotency_key=idempotency_key,
    )
    fa = acct("fixed_assets")
    memo = f"Compra de activo: {a.name}"
    if funding == "cash":
        ledger.post(on=acquired_on, memo=memo, source=S.ASSET, source_id=a.id,
                    lines=[(fa, cost, ZERO), (money.ledger, ZERO, cost)], cash_flow=ASSET_FLOW[category], user=user)
    elif funding == "credit":
        ledger.post(on=acquired_on, memo=memo, source=S.ASSET, source_id=a.id,
                    lines=[(fa, cost, ZERO), (acct("payable"), ZERO, cost)], user=user)
        Payable.objects.create(asset=a, supplier=a.supplier, concept=memo, original_amount=cost,
                               issued_on=acquired_on, due_on=due_on or acquired_on)
    else:
        ledger.post(on=acquired_on, memo=f"Activo existente: {a.name}", source=S.ASSET, source_id=a.id,
                    lines=[(fa, cost, ZERO), (acct("opening"), ZERO, cost)], user=user)
    audit(user, "create", a, f"Activo registrado: {a.name} ({cost})")
    return a


def post_depreciation(upto: date | None = None, user=None) -> int:
    """Registra la depreciación de cada mes ya terminado (o hasta `upto`). Idempotente."""
    upto = month_start(upto or (month_start(today()) - timedelta(days=1)))
    n = 0
    for a in FixedAsset.objects.exclude(status=FixedAsset.Status.CANCELLED):
        done = set(a.depreciations.filter(reversed=False).values_list("month", flat=True))
        limit = upto
        if a.status == FixedAsset.Status.DISPOSED and a.disposed_on:
            limit = min(limit, month_start(a.disposed_on) - timedelta(days=1))
        for m, amt in depreciation_schedule(a):
            if m > limit or m in done or ledger.is_closed(m):
                continue
            with transaction.atomic():
                e = ledger.post(on=month_end(m), memo=f"Depreciación {ledger.month_name(m)}: {a.name}",
                                source=S.DEPRECIATION, source_id=a.id,
                                lines=[(acct("depreciation"), amt, ZERO), (acct("accum_depreciation"), ZERO, amt)],
                                user=user, key=f"dep:{a.id}:{m.isoformat()}")
                DepreciationEntry.objects.create(asset=a, month=m, amount=amt, entry=e)
            n += 1
    return n


def missing_depreciation(start: date, end: date) -> int:
    """Meses de depreciación que ya debieron registrarse en [start, end] y no están."""
    n = 0
    for a in FixedAsset.objects.exclude(status=FixedAsset.Status.CANCELLED):
        done = set(a.depreciations.filter(reversed=False).values_list("month", flat=True))
        stop = month_start(a.disposed_on) if a.status == FixedAsset.Status.DISPOSED and a.disposed_on else None
        for m, _ in depreciation_schedule(a):
            if stop and m >= stop:
                break
            if month_start(start) <= m <= end and month_end(m) < today() and m not in done:
                n += 1
    return n


@transaction.atomic
def dispose_asset(a: FixedAsset, *, user, on: date, sale_amount=0, money_account_id: int | None = None,
                  reason: str = "") -> FixedAsset:
    if a.status != FixedAsset.Status.ACTIVE:
        raise ServiceError("El activo no está en uso.")
    _not_future(on, "La fecha")
    if on < a.acquired_on:
        raise ServiceError("La baja no puede ser antes de la adquisición.")
    sale = q(sale_amount or 0)
    money = _money(money_account_id) if sale > 0 else None
    a.status, a.disposed_on, a.sale_amount = FixedAsset.Status.DISPOSED, on, sale
    a.notes = (a.notes + (f" · Baja: {reason}" if reason else ""))[:300]
    a.save()
    post_depreciation(month_start(on) - timedelta(days=1), user=user)
    accum = accumulated_depreciation(a)
    book = q(a.cost - accum)
    lines = [(acct("accum_depreciation"), accum, ZERO), (acct("fixed_assets"), ZERO, a.cost)]
    if sale > 0:
        lines.append((money.ledger, sale, ZERO))
    result = q(sale - book)
    if result > 0:
        lines.append((acct("asset_gain"), ZERO, result))
    elif result < 0:
        lines.append((acct("asset_loss"), -result, ZERO))
    ledger.post(on=on, memo=f"Baja de activo: {a.name}", source=S.ASSET, source_id=a.id, lines=lines,
                cash_flow="inv_sale" if sale > 0 else "", user=user)
    audit(user, "dispose", a, f"Baja de activo {a.name}: venta {sale}, valor en libros {book}", {"motivo": reason})
    return a


@transaction.atomic
def cancel_asset(a: FixedAsset, *, user, reason: str) -> FixedAsset:
    if not reason.strip():
        raise ServiceError("Escribe el motivo.")
    if a.status == FixedAsset.Status.CANCELLED:
        return a
    pb = getattr(a, "payable", None)
    if pb and pb.payments.filter(status=DocStatus.ACTIVE).exists():
        raise ServiceError("El activo tiene pagos registrados: cancélalos primero.")
    for dep in a.depreciations.filter(reversed=False):
        ledger.reverse(dep.entry, user=user, memo=f"Cancelación de depreciación: {a.name}")
        dep.reversed = True
        dep.save(update_fields=["reversed"])
    ledger.reverse_source(S.ASSET, a.id, user=user, memo=f"Cancelación de activo: {a.name}")
    if pb:
        pb.status, pb.cancel_reason = Payable.Status.CANCELLED, reason.strip()
        pb.save()
    a.status, a.cancel_reason = FixedAsset.Status.CANCELLED, reason.strip()
    a.save()
    audit(user, "cancel", a, f"Activo cancelado: {a.name}", {"motivo": reason})
    return a


# ---------------- Periodos ----------------


@transaction.atomic
def close_period(*, user, year: int, month: int) -> FinancialPeriod:
    first = date(year, month, 1)
    last = month_end(first)
    if last >= today():
        raise ServiceError("Solo se pueden cerrar meses que ya terminaron.")
    generate_recurring(upto=last, user=user)
    post_depreciation(first, user=user)
    p, _ = FinancialPeriod.objects.get_or_create(year=year, month=month)
    if p.closed:
        return p
    from django.utils import timezone

    p.closed, p.closed_at, p.closed_by = True, timezone.now(), user
    p.save()
    audit(user, "close", p, f"Periodo cerrado: {ledger.month_name(first)}")
    return p


@transaction.atomic
def reopen_period(*, user, year: int, month: int, reason: str) -> FinancialPeriod:
    if not reason.strip():
        raise ServiceError("Escribe por qué se reabre el periodo.")
    p = FinancialPeriod.objects.filter(year=year, month=month).first()
    if not p or not p.closed:
        raise ServiceError("Ese periodo no está cerrado.")
    p.closed, p.notes = False, f"Reabierto: {reason.strip()}"[:200]
    p.save()
    audit(user, "reopen", p, f"Periodo reabierto: {ledger.month_name(date(year, month, 1))}", {"motivo": reason})
    return p


# ---------------- Presupuestos ----------------


def budget_range(b: Budget) -> tuple[date, date]:
    if b.month:
        first = date(b.year, b.month, 1)
        return first, month_end(first)
    return date(b.year, 1, 1), date(b.year, 12, 31)


def _budget_editable(b: Budget):
    _, end = budget_range(b)
    if end < month_start(today()):
        raise ServiceError("Ese presupuesto ya pasó: solo se pueden editar presupuestos actuales o futuros.")


def _set_items(b: Budget, items: list[dict]):
    seen = set()
    rows = []
    for it in items:
        cid = int(it["category_id"])
        amt = q(it["amount"])
        if amt < 0:
            raise ServiceError("Los importes del presupuesto no pueden ser negativos.")
        if cid in seen:
            raise ServiceError("Hay categorías repetidas en el presupuesto.")
        seen.add(cid)
        cat = LedgerAccount.objects.filter(id=cid, type__in=["income", "expense"]).first()
        if not cat:
            raise ServiceError("Categoría inválida en el presupuesto.")
        rows.append(BudgetItem(budget=b, category=cat, amount=amt))
    b.items.all().delete()
    BudgetItem.objects.bulk_create(rows)


@transaction.atomic
def create_budget(*, user, year: int, month: int | None, scenario: str, notes: str, items: list[dict]) -> Budget:
    if scenario not in Budget.Scenario.values:
        raise ServiceError("Escenario inválido.")
    if month is not None and not 1 <= month <= 12:
        raise ServiceError("Mes inválido.")
    if Budget.objects.filter(year=year, month=month, scenario=scenario).exists():
        raise ServiceError("Ya existe un presupuesto para ese periodo y escenario.")
    b = Budget(year=year, month=month, scenario=scenario, notes=notes.strip())
    _budget_editable(b)
    b.save()
    _set_items(b, items)
    audit(user, "create", b, f"Presupuesto creado: {budget_label(b)}")
    return b


@transaction.atomic
def update_budget(b: Budget, *, user, notes: str, items: list[dict]) -> Budget:
    _budget_editable(b)
    before = {str(i.category_id): str(i.amount) for i in b.items.all()}
    b.notes = notes.strip()
    b.save()
    _set_items(b, items)
    audit(user, "update", b, f"Presupuesto editado: {budget_label(b)}", {"antes": before})
    return b


@transaction.atomic
def duplicate_budget(b: Budget, *, user, year: int, month: int | None, scenario: str | None = None,
                     income_pct=0, expense_pct=0) -> Budget:
    """Copia un presupuesto a otro periodo o escenario, opcionalmente ajustando ingresos y gastos en %."""
    inc_f = 1 + Decimal(str(income_pct)) / 100
    exp_f = 1 + Decimal(str(expense_pct)) / 100
    items = [
        {"category_id": i.category_id, "amount": q(i.amount * (inc_f if i.category.type == "income" else exp_f))}
        for i in b.items.select_related("category")
    ]
    return create_budget(user=user, year=year, month=month, scenario=scenario or b.scenario,
                         notes=f"Copia de {budget_label(b)}", items=items)


@transaction.atomic
def delete_budget(b: Budget, *, user):
    _budget_editable(b)
    label = budget_label(b)
    b.delete()
    audit(user, "delete", None, f"Presupuesto eliminado: {label}")


def budget_label(b: Budget) -> str:
    period = ledger.month_name(date(b.year, b.month, 1)) if b.month else f"año {b.year}"
    return f"{period} · {Budget.Scenario(b.scenario).label}"


# ---------------- Ajustes ----------------


@transaction.atomic
def update_settings(*, user, data: dict) -> FinanceSettings:
    s = FinanceSettings.load()
    for field in ("cash_account", "transfer_account", "card_account", "other_account"):
        if field in data:
            setattr(s, field, _money(data[field], required=False))
    if "variable_cost_per_member" in data:
        v = data["variable_cost_per_member"]
        s.variable_cost_per_member = None if v in (None, "") else q(v)
    if "receivable_days" in data:
        s.receivable_days = max(0, int(data["receivable_days"]))
    s.save()
    audit(user, "update", s, "Ajustes de finanzas actualizados")
    return s


def nightly():
    """Llamado por el cron diario: obligaciones recurrentes y depreciación de meses terminados."""
    return generate_recurring(), post_depreciation()
