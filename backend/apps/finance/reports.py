"""Reportes: todo se calcula a partir del libro diario (pólizas), nunca de capturas aparte."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal

from django.db.models import Sum

from apps.common import add_months, today

from . import services as sv
from .ledger import ZERO, month_end, month_name, month_start, q
from .models import (
    Budget,
    FinancialPeriod,
    FixedAsset,
    JournalLine,
    LedgerAccount,
    MoneyAccount,
    Payable,
    Receivable,
)

L = LedgerAccount.Line

INCOME_ROWS = [L.MEMBERSHIPS, L.SIGNUPS, L.SERVICES, L.SALES, L.OTHER_INCOME, L.DISCOUNTS]
COST_ROWS = [L.COGS, L.DIRECT_COSTS]
OPEX_ROWS = [L.RENT, L.PAYROLL, L.UTILITIES, L.MAINTENANCE, L.ADVERTISING, L.ADMIN, L.DEPRECIATION, L.OTHER_OPEX]
FIN_ROWS = [L.INTEREST_EXPENSE, L.INTEREST_INCOME, L.OTHER_FINANCIAL]


def s(x) -> str:
    return str(q(x))


def pct(num, den) -> float | None:
    if not den:
        return None
    return round(float(Decimal(num) / Decimal(den) * 100), 1)


def var_pct(cur, prev) -> float | None:
    if not prev:
        return None
    return round(float((Decimal(cur) - Decimal(prev)) / abs(Decimal(prev)) * 100), 1)


def months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


def previous_range(start: date, end: date) -> tuple[date, date]:
    """Mismo largo, inmediatamente antes. Si son meses completos, los meses anteriores."""
    if start.day == 1 and end == month_end(end):
        n = months_between(start, end)
        ps = add_months(start, -n)
        return ps, start - timedelta(days=1)
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1)


def year_ago_range(start: date, end: date) -> tuple[date, date]:
    e = add_months(end, -12)
    if end == month_end(end):
        e = month_end(e)
    return add_months(start, -12), e


# ---------------- Saldos por cuenta ----------------


def _accounts() -> dict[int, LedgerAccount]:
    return {a.id: a for a in LedgerAccount.objects.all()}


def sums(start: date, end: date) -> dict[int, Decimal]:
    """Importe natural por cuenta en el rango (ingreso: abonos−cargos; resto: cargos−abonos)."""
    accs = _accounts()
    rows = (
        JournalLine.objects.filter(entry__date__gte=start, entry__date__lte=end)
        .values("account_id")
        .annotate(d=Sum("debit"), c=Sum("credit"))
    )
    out = {}
    for r in rows:
        a = accs[r["account_id"]]
        d, c = q(r["d"] or 0), q(r["c"] or 0)
        out[a.id] = c - d if a.type in ("income", "liability", "equity") else d - c
    return out


def pnl_values(start: date, end: date) -> dict:
    accs = _accounts()
    amounts = sums(start, end)
    by_line: dict[str, Decimal] = defaultdict(lambda: ZERO)
    details: dict[str, list] = defaultdict(list)
    fin_effect = ZERO
    for aid, amt in amounts.items():
        a = accs[aid]
        if a.type not in ("income", "expense") or not amt:
            continue
        if a.line in FIN_ROWS:
            effect = amt if a.type == "income" else -amt
            by_line[a.line] += effect
            fin_effect += effect
            details[a.line].append({"name": a.name, "amount": s(effect)})
            continue
        by_line[a.line] += amt
        details[a.line].append({"name": a.name, "amount": s(amt), "category_id": a.id})
    revenue = sum((by_line[k] for k in INCOME_ROWS), ZERO)
    costs = sum((by_line[k] for k in COST_ROWS), ZERO)
    opex = sum((by_line[k] for k in OPEX_ROWS), ZERO)
    gross = revenue - costs
    operating = gross - opex
    ebt = operating + fin_effect
    taxes = by_line[L.TAXES]
    net = ebt - taxes
    return {
        "lines": dict(by_line),
        "details": dict(details),
        "revenue": revenue,
        "costs": costs,
        "gross": gross,
        "opex": opex,
        "operating": operating,
        "financial": fin_effect,
        "ebt": ebt,
        "taxes": taxes,
        "net": net,
        "depreciation": by_line[L.DEPRECIATION],
        "ebitda": operating + by_line[L.DEPRECIATION],
        "expenses_total": costs + opex + taxes + sum((-v for k, v in by_line.items() if k in FIN_ROWS and v < 0), ZERO),
        "fin_income": sum((v for k, v in by_line.items() if k in FIN_ROWS and v > 0), ZERO),
    }


def _warnings(start: date, end: date, v: dict) -> list[str]:
    w = []
    if end >= today():
        w.append("El periodo aún no termina: las cifras pueden cambiar.")
    closed = set(FinancialPeriod.objects.filter(closed=True).values_list("year", "month"))
    m, open_months = month_start(start), 0
    while m <= end:
        if (m.year, m.month) not in closed:
            open_months += 1
        m = add_months(m, 1)
    if open_months:
        w.append(f"{open_months} mes(es) del periodo no están cerrados.")
    if not v["taxes"]:
        w.append("No hay impuestos registrados: la utilidad neta no los incluye.")
    missing = sv.missing_depreciation(start, end)
    if missing:
        w.append(f"Faltan {missing} registro(s) de depreciación de activos.")
    if v["lines"].get(L.SALES) and not v["lines"].get(L.COGS):
        w.append("Hay ventas de productos sin costo de mercancía registrado.")
    return w


def income_statement(start: date, end: date, compare: str = "previous") -> dict:
    cur = pnl_values(start, end)
    ps, pe = previous_range(start, end) if compare == "previous" else year_ago_range(start, end)
    prev = pnl_values(ps, pe)
    labels = dict(L.choices)
    rows = []

    def add(kind, key, label, cur_v, prev_v, details=None):
        rows.append({"kind": kind, "key": key, "label": label, "amount": s(cur_v), "prev": s(prev_v),
                     "var_pct": var_pct(cur_v, prev_v), "details": details or []})

    def section(title, keys):
        rows.append({"kind": "header", "key": title, "label": title})
        for k in keys:
            label = "Descuentos y devoluciones" if k == L.DISCOUNTS else labels[k]
            add("line", k, label, cur["lines"].get(k, ZERO), prev["lines"].get(k, ZERO), cur["details"].get(k))

    section("Ingresos", INCOME_ROWS)
    add("subtotal", "revenue", "Total de ingresos netos", cur["revenue"], prev["revenue"])
    section("Costos de venta y servicios", COST_ROWS)
    add("subtotal", "costs", "Total de costos", cur["costs"], prev["costs"])
    add("total", "gross", "Utilidad bruta", cur["gross"], prev["gross"])
    section("Gastos operativos", OPEX_ROWS)
    add("subtotal", "opex", "Total de gastos operativos", cur["opex"], prev["opex"])
    add("total", "operating", "Utilidad operativa", cur["operating"], prev["operating"])
    section("Resultado financiero", FIN_ROWS)
    add("subtotal", "financial", "Resultado financiero neto", cur["financial"], prev["financial"])
    add("total", "ebt", "Utilidad antes de impuestos", cur["ebt"], prev["ebt"])
    add("line", "taxes", "Impuestos", cur["taxes"], prev["taxes"], cur["details"].get(L.TAXES))
    add("total", "net", "Utilidad neta", cur["net"], prev["net"])

    warnings = _warnings(start, end, cur)
    has_assets = FixedAsset.objects.filter(acquired_on__lte=end).exclude(status="cancelled").exists()
    return {
        "start": start, "end": end, "prev_start": ps, "prev_end": pe, "compare": compare,
        "rows": rows,
        "metrics": {
            "gross_margin": pct(cur["gross"], cur["revenue"]),
            "operating_margin": pct(cur["operating"], cur["revenue"]),
            "net_margin": pct(cur["net"], cur["revenue"]),
            "ebitda": s(cur["ebitda"]),
            "ebitda_available": not sv.missing_depreciation(start, end) and (has_assets or cur["depreciation"] == 0),
            "prev_gross_margin": pct(prev["gross"], prev["revenue"]),
            "prev_operating_margin": pct(prev["operating"], prev["revenue"]),
            "prev_net_margin": pct(prev["net"], prev["revenue"]),
            "prev_ebitda": s(prev["ebitda"]),
        },
        "preliminary": bool(warnings),
        "warnings": warnings,
    }


# ---------------- Flujo de efectivo (método directo) ----------------


def _cash_lines():
    return JournalLine.objects.filter(account__line=L.CASH)


def cash_balance(upto: date | None = None) -> Decimal:
    qs = _cash_lines()
    if upto:
        qs = qs.filter(entry__date__lte=upto)
    t = qs.aggregate(d=Sum("debit"), c=Sum("credit"))
    return q((t["d"] or 0) - (t["c"] or 0))


def cash_flow(start: date, end: date) -> dict:
    before = _cash_lines().filter(entry__date__lt=start).aggregate(d=Sum("debit"), c=Sum("credit"))
    opening = q((before["d"] or 0) - (before["c"] or 0))
    per_entry = (
        _cash_lines()
        .filter(entry__date__gte=start, entry__date__lte=end)
        .values("entry_id", "entry__cash_flow")
        .annotate(d=Sum("debit"), c=Sum("credit"))
    )
    by_code: dict[str, Decimal] = defaultdict(lambda: ZERO)
    inflows = outflows = ZERO
    for r in per_entry:
        net = q((r["d"] or 0) - (r["c"] or 0))
        code = r["entry__cash_flow"]
        if code == "opening":
            opening += net  # saldos iniciales capturados dentro del periodo
            continue
        if code in sv.NON_FLOW:
            continue  # transferencias entre cuentas propias: no son entradas ni salidas
        by_code[code] += net
        if net > 0:
            inflows += net
        else:
            outflows += -net
    sections = []
    for key, label, items in sv.CASH_FLOW_SECTIONS:
        lines = [{"key": c, "label": lab, "amount": s(by_code.get(c, ZERO))} for c, lab in items]
        sections.append({"key": key, "label": label, "lines": lines,
                         "total": s(sum((by_code.get(c, ZERO) for c, _ in items), ZERO))})
    net = inflows - outflows
    accounts = []
    for m in MoneyAccount.objects.select_related("ledger"):
        agg = JournalLine.objects.filter(account=m.ledger)
        op = agg.filter(entry__date__lt=start).aggregate(d=Sum("debit"), c=Sum("credit"))
        mid = agg.filter(entry__date__gte=start, entry__date__lte=end).aggregate(d=Sum("debit"), c=Sum("credit"))
        o = q((op["d"] or 0) - (op["c"] or 0))
        i_, out_ = q(mid["d"] or 0), q(mid["c"] or 0)
        if not (m.active or o or i_ or out_):
            continue
        accounts.append({"id": m.id, "name": m.name, "kind": m.kind, "opening": s(o), "inflows": s(i_),
                         "outflows": s(out_), "closing": s(o + i_ - out_)})
    return {
        "start": start, "end": end, "opening": s(opening), "inflows": s(inflows), "outflows": s(outflows),
        "net": s(net), "closing": s(opening + net), "sections": sections, "accounts": accounts,
        "check": s(cash_balance(end)),
    }


# ---------------- Miembros y punto de equilibrio ----------------


def active_members() -> list:
    from apps.accounts.models import Profile
    from apps.memberships.services import current_membership, display_status, has_access

    out = []
    for p in Profile.objects.filter(role=Profile.Role.MEMBER).exclude(status=Profile.Status.BLOCKED).select_related("user"):
        m = current_membership(p.user)
        if m and has_access(display_status(m)):
            out.append(m)
    return out


def avg_monthly_price(memberships: list) -> Decimal:
    from apps.memberships.models import Plan

    vals = []
    for m in memberships:
        last = m.payments.order_by("-paid_at", "-id").first()
        price = last.amount_mxn if last else m.plan.price_mxn
        vals.append(Decimal(price) / max(1, m.plan.duration_months))
    if not vals:
        vals = [Decimal(p.price_mxn) / max(1, p.duration_months) for p in Plan.objects.filter(active=True)]
    return q(sum(vals) / len(vals)) if vals else ZERO


def _avg_monthly(classification: str, months: int = 3) -> tuple[Decimal, int]:
    end = month_start(today()) - timedelta(days=1)
    start = month_start(add_months(end, -(months - 1)))
    rows = (
        JournalLine.objects.filter(entry__date__gte=start, entry__date__lte=end, account__type="expense",
                                   account__classification=classification)
        .exclude(account__line__in=[L.TAXES, L.INTEREST_EXPENSE, L.OTHER_FINANCIAL])
        .aggregate(d=Sum("debit"), c=Sum("credit"))
    )
    total = q((rows["d"] or 0) - (rows["c"] or 0))
    with_data = (
        JournalLine.objects.filter(entry__date__gte=start, entry__date__lte=end)
        .dates("entry__date", "month")
        .count()
    )
    return (q(total / with_data) if with_data else ZERO), with_data


def breakeven(fixed, price, variable, members: int, target=0) -> dict:
    fixed, price, variable, target = (Decimal(str(x or 0)) for x in (fixed, price, variable, target))
    contribution = q(price - variable)
    out = {
        "fixed_costs": s(fixed), "price": s(price), "variable_cost": s(variable), "members": members,
        "target_profit": s(target), "contribution": s(contribution), "reachable": contribution > 0,
        "estimated_profit": s(members * contribution - fixed),
    }
    if contribution <= 0:
        out.update(members_needed=None, gap=None, revenue_needed=None, safety_margin_pct=None,
                   members_for_target=None, chart=[])
        return out
    needed = int((fixed / contribution).to_integral_value(rounding=ROUND_CEILING)) if fixed > 0 else 0
    for_target = int(((fixed + target) / contribution).to_integral_value(rounding=ROUND_CEILING))
    top = max(needed, members, for_target, 10)
    top = int(top * 1.4) + 1
    step = max(1, top // 30)
    chart = [{"members": x, "revenue": s(price * x), "costs": s(fixed + variable * x)} for x in range(0, top + 1, step)]
    out.update(
        members_needed=needed,
        gap=members - needed,
        revenue_needed=s(price * needed),
        safety_margin_pct=pct(members - needed, members) if members else None,
        members_for_target=for_target,
        chart=chart,
    )
    return out


def breakeven_defaults() -> dict:
    ms = active_members()
    n = len(ms)
    fixed, months_fixed = _avg_monthly("fixed")
    var_total, months_var = _avg_monthly("variable")
    settings_var = sv.FinanceSettings.load().variable_cost_per_member
    var_member = q(settings_var) if settings_var is not None else (q(var_total / n) if n else ZERO)
    return {
        "fixed_costs": s(fixed),
        "price": s(avg_monthly_price(ms)),
        "variable_cost": s(var_member),
        "members": n,
        "basis": {
            "months_with_data": max(months_fixed, months_var),
            "variable_from_settings": settings_var is not None,
        },
    }


# ---------------- Cuentas por cobrar / pagar ----------------

BUCKETS = [("current", "Por vencer"), ("d30", "1 a 30 días"), ("d60", "31 a 60 días"), ("d90", "61 a 90 días"), ("d90p", "Más de 90 días")]


def _bucket(days: int) -> str:
    if days <= 0:
        return "current"
    if days <= 30:
        return "d30"
    if days <= 60:
        return "d60"
    if days <= 90:
        return "d90"
    return "d90p"


def receivable_row(r: Receivable) -> dict:
    paid, disc = sv.receivable_paid(r)
    bal = sv.receivable_balance(r)
    late = (today() - r.due_on).days if bal > 0 else 0
    status = r.status
    if status in ("pending", "partial") and late > 0:
        status = "overdue"
    return {
        "id": r.id, "income_id": r.income_id, "customer_id": r.customer_id, "customer_name": r.customer_name,
        "concept": r.concept, "category": r.income.category.name, "original_amount": s(r.original_amount),
        "paid_amount": s(paid), "discount_amount": s(disc), "balance": s(bal), "issued_on": r.issued_on,
        "due_on": r.due_on, "days_overdue": max(0, late), "status": status, "cancel_reason": r.cancel_reason,
        "payments": [
            {"id": p.id, "kind": p.kind, "amount": s(p.amount), "date": p.date, "method": p.method,
             "account": p.money_account.name if p.money_account else "", "reference": p.reference, "notes": p.notes,
             "status": p.status, "from_membership": bool(p.membership_payment_ref)}
            for p in r.payments.select_related("money_account")
        ],
    }


def receivables(status: str = "open", q_: str = "") -> dict:
    qs = Receivable.objects.select_related("income__category").prefetch_related("payments__money_account")
    if q_:
        qs = qs.filter(customer_name__icontains=q_) | qs.filter(concept__icontains=q_)
    rows = [receivable_row(r) for r in qs]
    aging = {k: ZERO for k, _ in BUCKETS}
    for r in rows:
        if r["status"] in ("pending", "partial", "overdue"):
            aging[_bucket(r["days_overdue"])] += Decimal(r["balance"])
    if status == "open":
        rows = [r for r in rows if r["status"] in ("pending", "partial", "overdue")]
    elif status != "all":
        rows = [r for r in rows if r["status"] == status]
    return {
        "rows": rows,
        "aging": [{"key": k, "label": lab, "amount": s(aging[k])} for k, lab in BUCKETS],
        "total": s(sum(aging.values(), ZERO)),
    }


def payable_row(p: Payable) -> dict:
    paid = sv.payable_paid(p)
    bal = sv.payable_balance(p)
    late = (today() - p.due_on).days if bal > 0 else 0
    status = p.status
    if status in ("pending", "partial") and late > 0:
        status = "overdue"
    attachment = (p.expense.attachment_id if p.expense_id else p.asset.attachment_id if p.asset_id else None)
    return {
        "id": p.id, "expense_id": p.expense_id, "asset_id": p.asset_id, "supplier": p.supplier, "concept": p.concept,
        "category": p.category.name if p.category else "Activo fijo", "original_amount": s(p.original_amount),
        "paid_amount": s(paid), "balance": s(bal), "issued_on": p.issued_on, "due_on": p.due_on,
        "days_overdue": max(0, late), "status": status, "attachment_id": attachment,
        "recurring": bool(p.expense_id and p.expense.recurring_id),
        "payments": [
            {"id": x.id, "amount": s(x.amount), "date": x.date, "method": x.method, "account": x.money_account.name,
             "reference": x.reference, "notes": x.notes, "status": x.status}
            for x in p.payments.select_related("money_account")
        ],
    }


def payables(status: str = "open", q_: str = "") -> dict:
    qs = Payable.objects.select_related("category", "expense", "asset").prefetch_related("payments__money_account")
    if q_:
        qs = qs.filter(supplier__icontains=q_) | qs.filter(concept__icontains=q_)
    rows = [payable_row(p) for p in qs]
    aging = {k: ZERO for k, _ in BUCKETS}
    for r in rows:
        if r["status"] in ("pending", "partial", "overdue"):
            aging[_bucket(r["days_overdue"])] += Decimal(r["balance"])
    if status == "open":
        rows = [r for r in rows if r["status"] in ("pending", "partial", "overdue")]
    elif status != "all":
        rows = [r for r in rows if r["status"] == status]
    return {"rows": rows, "aging": [{"key": k, "label": lab, "amount": s(aging[k])} for k, lab in BUCKETS],
            "total": s(sum(aging.values(), ZERO)), "upcoming": upcoming(30)}


def upcoming(days: int = 30) -> list[dict]:
    """Próximos vencimientos: obligaciones abiertas + gastos recurrentes que aún no se generan."""
    limit = today() + timedelta(days=days)
    out = []
    for p in Payable.objects.filter(status__in=["pending", "partial"], due_on__lte=limit).select_related("category"):
        out.append({"date": p.due_on, "concept": p.concept, "supplier": p.supplier, "amount": s(sv.payable_balance(p)),
                    "kind": "payable", "id": p.id, "overdue": p.due_on < today()})
    for rec in sv.RecurringExpense.objects.filter(active=True):
        done = set(rec.expenses.values_list("recognized_on", flat=True))
        for d in sv.occurrences(rec, today() + timedelta(days=1), limit):
            if d not in done:
                out.append({"date": d, "concept": rec.concept, "supplier": rec.supplier, "amount": s(rec.amount),
                            "kind": "recurring", "id": rec.id, "overdue": False})
    return sorted(out, key=lambda x: x["date"])


# ---------------- Presupuestos ----------------


def actual_by_category(start: date, end: date) -> dict[int, Decimal]:
    accs = _accounts()
    return {aid: amt for aid, amt in sums(start, end).items() if accs[aid].type in ("income", "expense")}


def budget_status(type_: str, budgeted: Decimal, actual: Decimal) -> tuple[str, bool]:
    if not budgeted:
        return ("sin_presupuesto", actual <= 0 if type_ == "expense" else True)
    used = actual / budgeted * 100
    if type_ == "income":
        if used >= 100:
            return "meta_cumplida", True
        if used >= 80:
            return "en_camino", True
        return "por_debajo", False
    if used > 100:
        return "excedido", False
    if used >= 90:
        return "al_limite", True
    return "dentro", True


def budget_comparison(b: Budget) -> dict:
    start, end = sv.budget_range(b)
    actual = actual_by_category(start, end)
    rows, totals = [], {"income": [ZERO, ZERO], "expense": [ZERO, ZERO]}
    listed = set()
    for it in b.items.select_related("category").order_by("category__type", "category__code"):
        c = it.category
        listed.add(c.id)
        rows.append(_budget_row(c, it.amount, actual.get(c.id, ZERO)))
        totals[c.type][0] += it.amount
        totals[c.type][1] += actual.get(c.id, ZERO)
    accs = _accounts()
    for aid, amt in actual.items():
        if aid not in listed and amt and accs[aid].type in ("income", "expense") and accs[aid].line not in (L.DEPRECIATION,):
            rows.append(_budget_row(accs[aid], ZERO, amt))
            totals[accs[aid].type][1] += amt
    alerts = [r for r in rows if r["status"] in ("excedido", "al_limite", "por_debajo")
              or (r["status"] == "sin_presupuesto" and r["type"] == "expense" and Decimal(r["actual"]) > 0)]
    return {
        "id": b.id, "year": b.year, "month": b.month, "scenario": b.scenario, "label": sv.budget_label(b),
        "notes": b.notes, "start": start, "end": end, "editable": end >= month_start(today()),
        "rows": rows,
        "totals": {
            k: {"budgeted": s(v[0]), "actual": s(v[1]), "diff": s(v[1] - v[0]), "used_pct": pct(v[1], v[0])}
            for k, v in totals.items()
        },
        "result": {"budgeted": s(totals["income"][0] - totals["expense"][0]),
                   "actual": s(totals["income"][1] - totals["expense"][1])},
        "alerts": [{"category": r["category"], "status": r["status"], "used_pct": r["used_pct"], "type": r["type"]} for r in alerts],
    }


def _budget_row(c: LedgerAccount, budgeted: Decimal, actual: Decimal) -> dict:
    status, favorable = budget_status(c.type, budgeted, actual)
    return {
        "category_id": c.id, "category": c.name, "type": c.type, "classification": c.classification,
        "budgeted": s(budgeted), "actual": s(actual), "diff": s(actual - budgeted),
        "var_pct": var_pct(actual, budgeted), "used_pct": pct(actual, budgeted), "status": status,
        "favorable": favorable,
    }


def budgets_for_range(start: date, end: date, scenario: str = "base") -> dict[int, Decimal]:
    """Presupuesto por categoría para un rango: el anual si el rango es el año exacto; si no, la suma de mensuales."""
    out: dict[int, Decimal] = defaultdict(lambda: ZERO)
    if start == date(start.year, 1, 1) and end == date(start.year, 12, 31):
        annual = Budget.objects.filter(year=start.year, month=None, scenario=scenario).first()
        if annual:
            for it in annual.items.all():
                out[it.category_id] += it.amount
            return out
    m = month_start(start)
    while m <= end:
        b = Budget.objects.filter(year=m.year, month=m.month, scenario=scenario).first()
        if b:
            for it in b.items.all():
                out[it.category_id] += it.amount
        m = add_months(m, 1)
    return out


# ---------------- Dashboard ----------------


def monthly_series(end: date, months: int = 12) -> list[dict]:
    out = []
    last = month_start(end)
    for i in range(months - 1, -1, -1):
        m = add_months(last, -i)
        e = month_end(m)
        v = pnl_values(m, e)
        cf = cash_flow(m, e)
        out.append({
            "month": f"{m.year}-{m.month:02d}", "label": month_name(m),
            "income": s(v["revenue"] + v["fin_income"]), "expenses": s(v["expenses_total"]),
            "gross": s(v["gross"]), "operating": s(v["operating"]), "net": s(v["net"]),
            "cash_net": cf["net"], "cash_balance": cf["closing"],
        })
    return out


def alerts() -> list[dict]:
    t = today()
    out = []
    rec = receivables("open")
    overdue = [r for r in rec["rows"] if r["status"] == "overdue"]
    if overdue:
        out.append({"level": "danger", "text": f"{len(overdue)} cuenta(s) por cobrar vencida(s)",
                    "amount": s(sum(Decimal(r["balance"]) for r in overdue)), "to": "cobrar"})
    pay = payables("open")
    late = [r for r in pay["rows"] if r["status"] == "overdue"]
    if late:
        out.append({"level": "danger", "text": f"{len(late)} obligación(es) por pagar vencida(s)",
                    "amount": s(sum(Decimal(r["balance"]) for r in late)), "to": "pagar"})
    soon = [r for r in pay["rows"] if r["status"] != "overdue" and (r["due_on"] - t).days <= 7]
    if soon:
        out.append({"level": "warning", "text": f"{len(soon)} pago(s) vencen en los próximos 7 días",
                    "amount": s(sum(Decimal(r["balance"]) for r in soon)), "to": "pagar"})
    b = Budget.objects.filter(year=t.year, month=t.month, scenario="base").first()
    if b:
        for a in budget_comparison(b)["alerts"]:
            if a["status"] in ("excedido", "al_limite"):
                out.append({"level": "danger" if a["status"] == "excedido" else "warning",
                            "text": f"Presupuesto de {a['category']}: {a['used_pct'] or 0:.0f}% utilizado", "to": "presupuestos"})
    for m in MoneyAccount.objects.filter(active=True):
        bal = sv.money_balance(m)
        if bal < 0:
            out.append({"level": "danger", "text": f"Saldo negativo en {m.name}", "amount": s(bal), "to": "caja"})
    prev = month_start(t) - timedelta(days=1)
    if (JournalLine.objects.filter(entry__date__lte=prev).exists()
            and not FinancialPeriod.objects.filter(year=prev.year, month=prev.month, closed=True).exists()):
        out.append({"level": "info", "text": f"El mes de {month_name(prev)} no está cerrado", "to": "periodos"})
    return out


def dashboard(start: date, end: date) -> dict:
    cur = pnl_values(start, end)
    ps, pe = previous_range(start, end)
    prev = pnl_values(ps, pe)
    cf = cash_flow(start, end)
    prev_cf = cash_flow(ps, pe)
    ms = active_members()
    n_members = len(ms)
    n_months = max(1, months_between(start, end))
    membership_rev = cur["lines"].get(L.MEMBERSHIPS, ZERO)
    be_def = breakeven_defaults()
    be = breakeven(be_def["fixed_costs"], be_def["price"], be_def["variable_cost"], n_members)
    budget = budgets_for_range(start, end)
    accs = _accounts()
    actual = actual_by_category(start, end)
    exp_budget = sum((v for k, v in budget.items() if accs[k].type == "expense"), ZERO)
    exp_actual_budgeted = sum((actual.get(k, ZERO) for k, v in budget.items() if accs[k].type == "expense"), ZERO)
    income_cats = sorted(
        [{"name": accs[k].name, "amount": s(v)} for k, v in actual.items() if accs[k].type == "income" and v > 0],
        key=lambda x: -Decimal(x["amount"]),
    )
    expense_cats = sorted(
        [{"name": accs[k].name, "amount": s(v), "classification": accs[k].classification}
         for k, v in actual.items() if accs[k].type == "expense" and v > 0],
        key=lambda x: -Decimal(x["amount"]),
    )
    bva = []
    for k, v in budget.items():
        bva.append({"name": accs[k].name, "type": accs[k].type, "budgeted": s(v), "actual": s(actual.get(k, ZERO))})
    series_months = min(24, max(6, months_between(start, end)))
    income_now = cur["revenue"] + cur["fin_income"]
    income_prev = prev["revenue"] + prev["fin_income"]
    rec = receivables("open")
    pay = payables("open")
    return {
        "start": start, "end": end, "prev_start": ps, "prev_end": pe,
        "kpis": {
            "income": s(income_now), "income_prev": s(income_prev), "income_var": var_pct(income_now, income_prev),
            "expenses": s(cur["expenses_total"]), "expenses_prev": s(prev["expenses_total"]),
            "expenses_var": var_pct(cur["expenses_total"], prev["expenses_total"]),
            "gross": s(cur["gross"]), "gross_prev": s(prev["gross"]),
            "operating": s(cur["operating"]), "operating_prev": s(prev["operating"]),
            "net": s(cur["net"]), "net_prev": s(prev["net"]), "net_var": var_pct(cur["net"], prev["net"]),
            "net_complete": cur["taxes"] != 0 and not sv.missing_depreciation(start, end) and end < today(),
            "margin": pct(cur["net"], cur["revenue"]), "margin_prev": pct(prev["net"], prev["revenue"]),
            "cash_flow": cf["net"], "cash_flow_prev": prev_cf["net"],
            "receivables": rec["total"], "payables": pay["total"],
            "cash": s(cash_balance()), "cash_at_end": cf["closing"],
            "breakeven_members": be["members_needed"], "breakeven_reachable": be["reachable"],
            "active_members": n_members,
            "arpm": s(membership_rev / n_months / n_members) if n_members else None,
            "budget_used_pct": pct(exp_actual_budgeted, exp_budget),
            "budget_expense": s(exp_budget),
        },
        "series": monthly_series(end, series_months),
        "income_by_category": income_cats,
        "expense_by_category": expense_cats,
        "budget_vs_actual": bva,
        "alerts": alerts(),
    }
