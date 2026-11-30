"""API de Finanzas (/api/finance/*). Toda ruta pasa por FinanceAuth: sesión + CSRF + correo exacto."""
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from ninja import File, Router, Schema
from ninja.errors import HttpError
from ninja.files import UploadedFile
from ninja.security import SessionAuth
from pydantic import Field

from apps.accounts.services import ServiceError
from apps.common import today

from . import exports, ledger, reports, services
from .models import (
    Attachment,
    AuditLog,
    BalanceCheck,
    Budget,
    CashMovement,
    Expense,
    FinanceSettings,
    FinancialPeriod,
    FixedAsset,
    Income,
    JournalLine,
    LedgerAccount,
    MoneyAccount,
    Payable,
    PayablePayment,
    Receivable,
    ReceivablePayment,
    RecurringExpense,
)


def _ip(request):
    fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (fwd.split(",")[0].strip() if fwd else request.META.get("REMOTE_ADDR")) or None


class FinanceAuth(SessionAuth):
    """Sesión de Django + CSRF (como el resto de la API) y, además, solo la cuenta autorizada."""

    def authenticate(self, request, key):
        user = super().authenticate(request, key)
        if not user:
            return None
        if not services.can_access(user):
            raise HttpError(403, "No tienes acceso al módulo de Finanzas.")
        ledger.current_ip.set(_ip(request))
        return user


router = Router(tags=["finanzas"], auth=FinanceAuth())
Method = Literal["cash", "transfer", "card", "other"]
s = reports.s


def _range(start: date | None, end: date | None) -> tuple[date, date]:
    if not start or not end:
        t = today()
        return t.replace(day=1), ledger.month_end(t)
    if end < start:
        raise ServiceError("La fecha final no puede ser antes de la inicial.")
    if (end - start).days > 366 * 5:
        raise ServiceError("El rango máximo es de 5 años.")
    return start, end


# ---------------- Acceso y catálogos ----------------


@router.get("/access")
def access(request):
    return {"allowed": True, "email": services.finance_email()}


def _category_out(c: LedgerAccount) -> dict:
    return {"id": c.id, "code": c.code, "name": c.name, "type": c.type, "line": c.line,
            "line_label": c.get_line_display(), "classification": c.classification, "active": c.active,
            "system": c.system_key is not None}


def _money_out(m: MoneyAccount) -> dict:
    return {"id": m.id, "name": m.name, "kind": m.kind, "kind_label": m.get_kind_display(), "notes": m.notes,
            "active": m.active, "balance": s(services.money_balance(m))}


@router.get("/meta")
def meta(request):
    from apps.accounts.models import Profile

    st = FinanceSettings.load()
    members = Profile.objects.filter(role=Profile.Role.MEMBER).order_by("full_name").values("user_id", "full_name")
    return {
        "categories": [_category_out(c) for c in LedgerAccount.objects.filter(is_category=True)],
        "accounts": [_money_out(m) for m in MoneyAccount.objects.select_related("ledger")],
        "members": [{"id": m["user_id"], "name": m["full_name"]} for m in members],
        "lines": {t: [{"value": v, "label": LedgerAccount.Line(v).label} for v in vs] for t, vs in services.LINE_FOR_TYPE.items()},
        "settings": {
            "cash_account": st.cash_account_id, "transfer_account": st.transfer_account_id,
            "card_account": st.card_account_id, "other_account": st.other_account_id,
            "variable_cost_per_member": s(st.variable_cost_per_member) if st.variable_cost_per_member is not None else None,
            "receivable_days": st.receivable_days,
        },
        "today": today(),
    }


class CategoryIn(Schema):
    name: str = Field(min_length=1, max_length=80)
    type: Literal["income", "expense"]
    line: str
    classification: Literal["fixed", "variable", ""] = ""
    active: bool = True


@router.post("/categories", response={201: dict})
def create_category(request, data: CategoryIn):
    c = services.save_category(user=request.user, category_id=None, name=data.name, type_=data.type, line=data.line,
                               classification=data.classification, active=data.active)
    return 201, _category_out(c)


@router.put("/categories/{cid}")
def update_category(request, cid: int, data: CategoryIn):
    c = services.save_category(user=request.user, category_id=cid, name=data.name, type_=data.type, line=data.line,
                               classification=data.classification, active=data.active)
    return _category_out(c)


class SettingsIn(Schema):
    cash_account: int | None = None
    transfer_account: int | None = None
    card_account: int | None = None
    other_account: int | None = None
    variable_cost_per_member: Decimal | None = Field(None, ge=0)
    receivable_days: int = Field(7, ge=0, le=365)


@router.put("/settings")
def put_settings(request, data: SettingsIn):
    services.update_settings(user=request.user, data=data.dict())
    return {"ok": True}


# ---------------- Comprobantes ----------------

ALLOWED_TYPES = {"application/pdf", "image/jpeg", "image/png", "image/webp", "image/heic", "application/xml", "text/xml"}


@router.post("/attachments", response={201: dict})
def upload_attachment(request, file: UploadedFile = File(...)):
    if file.size > 10 * 1024 * 1024:
        raise ServiceError("El comprobante pesa demasiado (máximo 10 MB).")
    ctype = (file.content_type or "").lower()
    if ctype not in ALLOWED_TYPES:
        raise ServiceError("Sube un PDF, una imagen o el XML de la factura.")
    a = Attachment(name=(file.name or "comprobante")[:200], content_type=ctype, size=file.size, uploaded_by=request.user)
    a.file.save(f"{today().isoformat()}-{file.name}"[:90], file, save=True)
    return 201, {"id": a.id, "name": a.name}


@router.get("/attachments/{aid}")
def download_attachment(request, aid: int):
    a = get_object_or_404(Attachment, id=aid)
    with a.file.open("rb") as fh:
        data = fh.read()
    resp = HttpResponse(data, content_type=a.content_type)
    resp["Content-Disposition"] = f'inline; filename="{a.name}"'
    resp["Cache-Control"] = "private, no-store"
    return resp


# ---------------- Ingresos ----------------


def _income_out(i: Income) -> dict:
    rec = getattr(i, "receivable", None)
    return {
        "id": i.id, "concept": i.concept, "category_id": i.category_id, "category": i.category.name,
        "line": i.category.line, "amount": s(i.amount), "recognized_on": i.recognized_on, "service_end": i.service_end,
        "collected_on": i.collected_on, "due_on": i.due_on, "customer_id": i.customer_id, "customer_name": i.customer_name,
        "method": i.method, "money_account": i.money_account.name if i.money_account else None,
        "money_account_id": i.money_account_id, "reference": i.reference, "description": i.description,
        "attachment_id": i.attachment_id, "status": i.status, "cancel_reason": i.cancel_reason,
        "from_membership": i.payment_ref is not None, "registered_by": i.registered_by.profile.full_name if i.registered_by_id and hasattr(i.registered_by, "profile") else None,
        "receivable": {"id": rec.id, "status": rec.status, "balance": s(services.receivable_balance(rec))} if rec else None,
        "created_at": i.created_at,
    }


@router.get("/incomes")
def list_incomes(request, start: date | None = None, end: date | None = None, category_id: int | None = None,
                 q: str = "", status: str = "all"):
    start, end = _range(start, end)
    qs = (Income.objects.filter(recognized_on__gte=start, recognized_on__lte=end)
          .select_related("category", "money_account", "registered_by__profile", "receivable"))
    if category_id:
        qs = qs.filter(category_id=category_id)
    if status in ("active", "cancelled"):
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(concept__icontains=q) | qs.filter(customer_name__icontains=q, recognized_on__gte=start, recognized_on__lte=end)
    rows = [_income_out(i) for i in qs[:500]]
    total = sum((Decimal(r["amount"]) for r in rows if r["status"] == "active"), Decimal(0))
    return {"rows": rows, "total": s(total), "start": start, "end": end}


class IncomeIn(Schema):
    concept: str = Field(min_length=1, max_length=120)
    category_id: int
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    recognized_on: date
    service_end: date | None = None
    collected: bool = True
    collected_on: date | None = None
    due_on: date | None = None
    customer_id: int | None = None
    customer_name: str = ""
    method: Method | Literal[""] = ""
    money_account_id: int | None = None
    reference: str = Field("", max_length=80)
    description: str = Field("", max_length=300)
    attachment_id: int | None = None
    idempotency_key: str | None = Field(None, max_length=80)


@router.post("/incomes", response={201: dict})
def create_income(request, data: IncomeIn):
    i = services.create_income(
        user=request.user, concept=data.concept, category_id=data.category_id, amount=data.amount,
        recognized_on=data.recognized_on, service_end=data.service_end,
        collected_on=(data.collected_on or data.recognized_on) if data.collected else None, due_on=data.due_on,
        customer_id=data.customer_id, customer_name=data.customer_name, method=data.method if data.collected else "",
        money_account_id=data.money_account_id, reference=data.reference, description=data.description,
        attachment_id=data.attachment_id, idempotency_key=data.idempotency_key,
    )
    return 201, _income_out(i)


class InfoIn(Schema):
    concept: str = ""
    reference: str = ""
    description: str = ""
    customer_name: str = ""
    supplier: str = ""
    notes: str = ""
    due_on: date | None = None
    attachment_id: int | None = None


# Las rutas fijas van antes que las de parámetro ({iid}) para que no las tapen.
@router.post("/incomes/sync-memberships")
def sync_memberships(request):
    return {"imported": services.sync_membership_payments(user=request.user)}


@router.patch("/incomes/{iid}")
def update_income(request, iid: int, data: InfoIn):
    i = services.update_income_info(get_object_or_404(Income, id=iid), user=request.user, concept=data.concept,
                                    reference=data.reference, description=data.description,
                                    customer_name=data.customer_name, attachment_id=data.attachment_id)
    return _income_out(i)


class CancelIn(Schema):
    reason: str = Field(min_length=3, max_length=200)


@router.post("/incomes/{iid}/cancel")
def cancel_income(request, iid: int, data: CancelIn):
    return _income_out(services.cancel_income(get_object_or_404(Income, id=iid), user=request.user, reason=data.reason))


# ---------------- Egresos ----------------


def _expense_out(e: Expense) -> dict:
    pb = getattr(e, "payable", None)
    if e.status == "cancelled":
        pay_status = "cancelled"
    elif pb:
        row = reports.payable_row(pb)
        pay_status = row["status"]
    else:
        pay_status = "paid"
    return {
        "id": e.id, "concept": e.concept, "category_id": e.category_id, "category": e.category.name,
        "classification": e.category.classification, "amount": s(e.amount), "recognized_on": e.recognized_on,
        "service_end": e.service_end, "paid_on": e.paid_on, "due_on": e.due_on, "supplier": e.supplier,
        "method": e.method, "money_account": e.money_account.name if e.money_account else None,
        "reference": e.reference, "notes": e.notes, "attachment_id": e.attachment_id, "status": e.status,
        "payment_status": pay_status, "cancel_reason": e.cancel_reason, "recurring_id": e.recurring_id,
        "payable_id": pb.id if pb else None, "balance": s(services.payable_balance(pb)) if pb else "0.00",
    }


@router.get("/expenses")
def list_expenses(request, start: date | None = None, end: date | None = None, category_id: int | None = None,
                  q: str = "", status: str = "all", classification: str = ""):
    start, end = _range(start, end)
    qs = (Expense.objects.filter(recognized_on__gte=start, recognized_on__lte=end)
          .select_related("category", "money_account", "payable"))
    if category_id:
        qs = qs.filter(category_id=category_id)
    if classification in ("fixed", "variable"):
        qs = qs.filter(category__classification=classification)
    if status in ("active", "cancelled"):
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(concept__icontains=q) | qs.filter(supplier__icontains=q, recognized_on__gte=start, recognized_on__lte=end)
    rows = [_expense_out(e) for e in qs[:500]]
    total = sum((Decimal(r["amount"]) for r in rows if r["status"] == "active"), Decimal(0))
    return {"rows": rows, "total": s(total), "start": start, "end": end}


class ExpenseIn(Schema):
    concept: str = Field(min_length=1, max_length=120)
    category_id: int
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    recognized_on: date
    service_end: date | None = None
    paid: bool = True
    paid_on: date | None = None
    due_on: date | None = None
    supplier: str = Field("", max_length=120)
    method: Method | Literal[""] = ""
    money_account_id: int | None = None
    reference: str = Field("", max_length=80)
    notes: str = Field("", max_length=300)
    attachment_id: int | None = None
    idempotency_key: str | None = Field(None, max_length=80)


@router.post("/expenses", response={201: dict})
def create_expense(request, data: ExpenseIn):
    e = services.create_expense(
        user=request.user, concept=data.concept, category_id=data.category_id, amount=data.amount,
        recognized_on=data.recognized_on, service_end=data.service_end,
        paid_on=(data.paid_on or data.recognized_on) if data.paid else None, due_on=data.due_on,
        supplier=data.supplier, method=data.method if data.paid else "", money_account_id=data.money_account_id,
        reference=data.reference, notes=data.notes, attachment_id=data.attachment_id,
        idempotency_key=data.idempotency_key,
    )
    return 201, _expense_out(e)


@router.patch("/expenses/{eid}")
def update_expense(request, eid: int, data: InfoIn):
    e = services.update_expense_info(get_object_or_404(Expense, id=eid), user=request.user, concept=data.concept,
                                     supplier=data.supplier, reference=data.reference, notes=data.notes,
                                     due_on=data.due_on, attachment_id=data.attachment_id)
    return _expense_out(e)


@router.post("/expenses/{eid}/cancel")
def cancel_expense(request, eid: int, data: CancelIn):
    return _expense_out(services.cancel_expense(get_object_or_404(Expense, id=eid), user=request.user, reason=data.reason))


# ---------------- Gastos recurrentes ----------------


def _recurring_out(r: RecurringExpense) -> dict:
    nxt = services.occurrences(r, today(), today() + timedelta(days=400))
    return {"id": r.id, "concept": r.concept, "category_id": r.category_id, "category": r.category.name,
            "amount": s(r.amount), "supplier": r.supplier, "frequency": r.frequency,
            "frequency_label": r.get_frequency_display(), "start_date": r.start_date, "end_date": r.end_date,
            "notes": r.notes, "active": r.active, "next_date": nxt[0] if nxt and r.active else None,
            "generated": r.expenses.count()}


@router.get("/recurring")
def list_recurring(request):
    return [_recurring_out(r) for r in RecurringExpense.objects.select_related("category")]


class RecurringIn(Schema):
    concept: str = Field(min_length=1, max_length=120)
    category_id: int
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    supplier: str = ""
    frequency: Literal["weekly", "monthly", "quarterly", "yearly"]
    start_date: date
    end_date: date | None = None
    notes: str = ""
    active: bool = True


@router.post("/recurring", response={201: dict})
def create_recurring(request, data: RecurringIn):
    r = services.save_recurring(user=request.user, recurring_id=None, **data.dict())
    return 201, _recurring_out(r)


@router.put("/recurring/{rid}")
def update_recurring(request, rid: int, data: RecurringIn):
    get_object_or_404(RecurringExpense, id=rid)
    return _recurring_out(services.save_recurring(user=request.user, recurring_id=rid, **data.dict()))


@router.post("/recurring/generate")
def generate_recurring(request):
    return {"created": services.generate_recurring(user=request.user)}


# ---------------- Cuentas por cobrar ----------------


@router.get("/receivables")
def list_receivables(request, status: str = "open", q: str = ""):
    return reports.receivables(status, q)


class ReceivablePaymentIn(Schema):
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    date: date
    kind: Literal["payment", "discount"] = "payment"
    method: Method | Literal[""] = ""
    money_account_id: int | None = None
    reference: str = Field("", max_length=80)
    notes: str = Field("", max_length=200)
    idempotency_key: str | None = Field(None, max_length=80)


@router.post("/receivables/{rid}/payments", response={201: dict})
def receivable_payment(request, rid: int, data: ReceivablePaymentIn):
    rec = get_object_or_404(Receivable, id=rid)
    services.add_receivable_payment(rec, user=request.user, amount=data.amount, on=data.date, kind=data.kind,
                                    method=data.method, money_account_id=data.money_account_id,
                                    reference=data.reference, notes=data.notes, idempotency_key=data.idempotency_key)
    rec.refresh_from_db()
    return 201, reports.receivable_row(rec)


@router.post("/receivables/payments/{pid}/cancel")
def cancel_receivable_payment(request, pid: int, data: CancelIn):
    p = get_object_or_404(ReceivablePayment, id=pid)
    services.cancel_receivable_payment(p, user=request.user, reason=data.reason)
    p.receivable.refresh_from_db()
    return reports.receivable_row(p.receivable)


@router.post("/receivables/{rid}/cancel")
def cancel_receivable(request, rid: int, data: CancelIn):
    rec = services.cancel_receivable(get_object_or_404(Receivable, id=rid), user=request.user, reason=data.reason)
    return reports.receivable_row(rec)


# ---------------- Cuentas por pagar ----------------


@router.get("/payables")
def list_payables(request, status: str = "open", q: str = ""):
    return reports.payables(status, q)


class PayablePaymentIn(Schema):
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    date: date
    method: Method
    money_account_id: int
    reference: str = Field("", max_length=80)
    notes: str = Field("", max_length=200)
    idempotency_key: str | None = Field(None, max_length=80)


@router.post("/payables/{pid}/payments", response={201: dict})
def payable_payment(request, pid: int, data: PayablePaymentIn):
    pb = get_object_or_404(Payable, id=pid)
    services.pay_payable(pb, user=request.user, amount=data.amount, on=data.date, method=data.method,
                         money_account_id=data.money_account_id, reference=data.reference, notes=data.notes,
                         idempotency_key=data.idempotency_key)
    pb.refresh_from_db()
    return 201, reports.payable_row(pb)


@router.post("/payables/payments/{pid}/cancel")
def cancel_payable_payment(request, pid: int, data: CancelIn):
    p = get_object_or_404(PayablePayment, id=pid)
    services.cancel_payable_payment(p, user=request.user, reason=data.reason)
    p.payable.refresh_from_db()
    return reports.payable_row(p.payable)


# ---------------- Caja y bancos ----------------


class MoneyAccountIn(Schema):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["cash", "bank", "terminal", "other"]
    notes: str = ""
    opening_balance: Decimal | None = Field(None, ge=0)
    opening_date: date | None = None


@router.post("/accounts", response={201: dict})
def create_account(request, data: MoneyAccountIn):
    m = services.create_money_account(user=request.user, **data.dict())
    return 201, _money_out(m)


class MoneyAccountPatch(Schema):
    name: str = Field(min_length=1, max_length=80)
    notes: str = ""
    active: bool = True


@router.put("/accounts/{mid}")
def update_account(request, mid: int, data: MoneyAccountPatch):
    m = services.update_money_account(get_object_or_404(MoneyAccount, id=mid), user=request.user, **data.dict())
    return _money_out(m)


@router.get("/accounts/{mid}/ledger")
def account_ledger(request, mid: int, start: date | None = None, end: date | None = None):
    """Movimientos de una caja o banco con saldo corrido; cada uno ligado a su operación de origen."""
    m = get_object_or_404(MoneyAccount, id=mid)
    start, end = _range(start, end)
    opening = ledger.balance(m.ledger, before=start)
    rows, bal = [], opening
    for ln in (JournalLine.objects.filter(account=m.ledger, entry__date__gte=start, entry__date__lte=end)
               .select_related("entry").order_by("entry__date", "entry_id")):
        bal += ln.debit - ln.credit
        e = ln.entry
        rows.append({"date": e.date, "memo": e.memo, "source": e.source, "source_label": e.get_source_display(),
                     "source_id": e.source_id, "inflow": s(ln.debit), "outflow": s(ln.credit), "balance": s(bal),
                     "entry_id": e.id})
    return {"account": _money_out(m), "opening": s(opening), "closing": s(bal), "rows": rows, "start": start, "end": end}


@router.get("/cash/movements")
def list_cash_movements(request, start: date | None = None, end: date | None = None):
    start, end = _range(start, end)
    qs = CashMovement.objects.filter(date__gte=start, date__lte=end).select_related("account", "to_account")
    return [{"id": m.id, "kind": m.kind, "kind_label": m.get_kind_display(), "date": m.date, "amount": s(m.amount),
             "account": m.account.name, "to_account": m.to_account.name if m.to_account else None,
             "description": m.description, "reference": m.reference, "status": m.status,
             "cancel_reason": m.cancel_reason} for m in qs]


class CashMovementIn(Schema):
    kind: Literal["opening", "transfer", "adjustment_in", "adjustment_out", "loan_in", "loan_payment",
                  "contribution", "withdrawal", "distribution"]
    date: date
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    account_id: int
    to_account_id: int | None = None
    description: str = Field("", max_length=200)
    reference: str = Field("", max_length=80)
    idempotency_key: str | None = Field(None, max_length=80)


@router.post("/cash/movements", response={201: dict})
def create_cash_movement(request, data: CashMovementIn):
    m = services.create_cash_movement(user=request.user, kind=data.kind, on=data.date, amount=data.amount,
                                      account_id=data.account_id, to_account_id=data.to_account_id,
                                      description=data.description, reference=data.reference,
                                      idempotency_key=data.idempotency_key)
    return 201, {"id": m.id}


@router.post("/cash/movements/{mid}/cancel")
def cancel_cash_movement(request, mid: int, data: CancelIn):
    services.cancel_cash_movement(get_object_or_404(CashMovement, id=mid), user=request.user, reason=data.reason)
    return {"ok": True}


@router.get("/cash/checks")
def list_checks(request):
    return [{"id": c.id, "kind": c.kind, "kind_label": c.get_kind_display(), "account": c.account.name,
             "date": c.date, "book_balance": s(c.book_balance), "actual_balance": s(c.actual_balance),
             "difference": s(c.difference), "notes": c.notes, "adjusted": c.adjustment_id is not None}
            for c in BalanceCheck.objects.select_related("account")[:100]]


class CheckIn(Schema):
    kind: Literal["count", "reconciliation"]
    account_id: int
    date: date
    actual_balance: Decimal = Field(max_digits=14, decimal_places=2)
    notes: str = Field("", max_length=300)
    adjust: bool = False


@router.post("/cash/checks", response={201: dict})
def create_check(request, data: CheckIn):
    c = services.create_balance_check(user=request.user, kind=data.kind, account_id=data.account_id, on=data.date,
                                      actual_balance=data.actual_balance, notes=data.notes, adjust=data.adjust)
    return 201, {"id": c.id, "book_balance": s(c.book_balance), "difference": s(c.difference)}


# ---------------- Activos ----------------


def _asset_out(a: FixedAsset, schedule: bool = False) -> dict:
    accum = services.accumulated_depreciation(a)
    out = {
        "id": a.id, "name": a.name, "category": a.category, "category_label": a.get_category_display(),
        "acquired_on": a.acquired_on, "cost": s(a.cost), "residual_value": s(a.residual_value),
        "useful_life_months": a.useful_life_months, "method": "Línea recta", "funding": a.funding,
        "monthly": s(services.monthly_depreciation(a)), "accumulated": s(accum),
        "book_value": s(a.cost - accum), "status": a.status, "status_label": a.get_status_display(),
        "disposed_on": a.disposed_on, "sale_amount": s(a.sale_amount) if a.sale_amount is not None else None,
        "supplier": a.supplier, "notes": a.notes, "attachment_id": a.attachment_id,
    }
    if schedule:
        done = {d.month: d for d in a.depreciations.filter(reversed=False)}
        out["schedule"] = [{"month": m, "amount": s(amt), "posted": m in done} for m, amt in services.depreciation_schedule(a)]
    return out


@router.get("/assets")
def list_assets(request):
    rows = [_asset_out(a) for a in FixedAsset.objects.all()]
    act = [r for r in rows if r["status"] == "active"]
    return {"rows": rows, "totals": {
        "cost": s(sum((Decimal(r["cost"]) for r in act), Decimal(0))),
        "accumulated": s(sum((Decimal(r["accumulated"]) for r in act), Decimal(0))),
        "book_value": s(sum((Decimal(r["book_value"]) for r in act), Decimal(0))),
    }, "missing_depreciation": services.missing_depreciation(date(2000, 1, 1), today())}


@router.post("/assets/depreciate")
def depreciate(request):
    return {"posted": services.post_depreciation(user=request.user)}


@router.get("/assets/{aid}")
def get_asset(request, aid: int):
    return _asset_out(get_object_or_404(FixedAsset, id=aid), schedule=True)


class AssetIn(Schema):
    name: str = Field(min_length=1, max_length=120)
    category: Literal["machine", "equipment", "furniture", "computer", "facilities"]
    acquired_on: date
    cost: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    residual_value: Decimal = Field(Decimal(0), ge=0, max_digits=14, decimal_places=2)
    useful_life_months: int = Field(ge=1, le=600)
    funding: Literal["cash", "credit", "existing"] = "cash"
    money_account_id: int | None = None
    supplier: str = ""
    due_on: date | None = None
    notes: str = ""
    attachment_id: int | None = None
    idempotency_key: str | None = Field(None, max_length=80)


@router.post("/assets", response={201: dict})
def create_asset(request, data: AssetIn):
    a = services.create_asset(user=request.user, **data.dict())
    return 201, _asset_out(a)


class DisposeIn(Schema):
    date: date
    sale_amount: Decimal = Field(Decimal(0), ge=0)
    money_account_id: int | None = None
    reason: str = Field(min_length=3, max_length=200)


@router.post("/assets/{aid}/dispose")
def dispose_asset(request, aid: int, data: DisposeIn):
    a = services.dispose_asset(get_object_or_404(FixedAsset, id=aid), user=request.user, on=data.date,
                               sale_amount=data.sale_amount, money_account_id=data.money_account_id, reason=data.reason)
    return _asset_out(a)


@router.post("/assets/{aid}/cancel")
def cancel_asset(request, aid: int, data: CancelIn):
    return _asset_out(services.cancel_asset(get_object_or_404(FixedAsset, id=aid), user=request.user, reason=data.reason))




# ---------------- Presupuestos ----------------


@router.get("/budgets")
def list_budgets(request):
    out = []
    for b in Budget.objects.all():
        start, end = services.budget_range(b)
        out.append({"id": b.id, "year": b.year, "month": b.month, "scenario": b.scenario,
                    "scenario_label": b.get_scenario_display(), "label": services.budget_label(b),
                    "editable": end >= ledger.month_start(today()), "items": b.items.count()})
    return out


@router.get("/budgets/{bid}")
def get_budget(request, bid: int):
    b = get_object_or_404(Budget, id=bid)
    data = reports.budget_comparison(b)
    data["items"] = [{"category_id": i.category_id, "amount": s(i.amount)} for i in b.items.all()]
    return data


class BudgetItemIn(Schema):
    category_id: int
    amount: Decimal = Field(ge=0, max_digits=14, decimal_places=2)


class BudgetIn(Schema):
    year: int = Field(ge=2000, le=2100)
    month: int | None = Field(None, ge=1, le=12)
    scenario: Literal["base", "optimistic", "conservative", "pessimistic"] = "base"
    notes: str = ""
    items: list[BudgetItemIn] = []


@router.post("/budgets", response={201: dict})
def create_budget(request, data: BudgetIn):
    b = services.create_budget(user=request.user, year=data.year, month=data.month, scenario=data.scenario,
                               notes=data.notes, items=[i.dict() for i in data.items])
    return 201, {"id": b.id}


class BudgetPatch(Schema):
    notes: str = ""
    items: list[BudgetItemIn]


@router.put("/budgets/{bid}")
def update_budget(request, bid: int, data: BudgetPatch):
    services.update_budget(get_object_or_404(Budget, id=bid), user=request.user, notes=data.notes,
                           items=[i.dict() for i in data.items])
    return {"ok": True}


class DuplicateIn(Schema):
    year: int = Field(ge=2000, le=2100)
    month: int | None = Field(None, ge=1, le=12)
    scenario: Literal["base", "optimistic", "conservative", "pessimistic"] | None = None
    income_pct: Decimal = Field(Decimal(0), ge=-100, le=1000)
    expense_pct: Decimal = Field(Decimal(0), ge=-100, le=1000)


@router.post("/budgets/{bid}/duplicate", response={201: dict})
def duplicate_budget(request, bid: int, data: DuplicateIn):
    b = services.duplicate_budget(get_object_or_404(Budget, id=bid), user=request.user, **data.dict())
    return 201, {"id": b.id}


@router.delete("/budgets/{bid}")
def delete_budget(request, bid: int):
    services.delete_budget(get_object_or_404(Budget, id=bid), user=request.user)
    return {"ok": True}


# ---------------- Reportes ----------------


@router.get("/dashboard")
def dashboard(request, start: date | None = None, end: date | None = None):
    start, end = _range(start, end)
    return reports.dashboard(start, end)


@router.get("/income-statement")
def income_statement(request, start: date | None = None, end: date | None = None,
                     compare: Literal["previous", "year"] = "previous"):
    start, end = _range(start, end)
    return reports.income_statement(start, end, compare)


@router.get("/cash-flow")
def cash_flow(request, start: date | None = None, end: date | None = None):
    start, end = _range(start, end)
    return reports.cash_flow(start, end)


@router.get("/breakeven")
def breakeven(request):
    d = reports.breakeven_defaults()
    return {"defaults": d, "result": reports.breakeven(d["fixed_costs"], d["price"], d["variable_cost"], d["members"])}


@router.get("/breakeven/simulate")
def breakeven_simulate(request, fixed: Decimal, price: Decimal, variable: Decimal, members: int, target: Decimal = Decimal(0)):
    return reports.breakeven(fixed, price, variable, members, target)


@router.get("/alerts")
def alerts(request):
    return reports.alerts()


# ---------------- Periodos y bitácora ----------------


@router.get("/periods")
def periods(request):
    t = today()
    first = JournalLine.objects.order_by("entry__date").values_list("entry__date", flat=True).first() or t
    closed = {(p.year, p.month): p for p in FinancialPeriod.objects.select_related("closed_by__profile")}
    out, m = [], ledger.month_start(first)
    while m <= t:
        p = closed.get((m.year, m.month))
        out.append({"year": m.year, "month": m.month, "label": ledger.month_name(m), "closed": bool(p and p.closed),
                    "closed_at": p.closed_at if p else None, "notes": p.notes if p else "",
                    "can_close": ledger.month_end(m) < t})
        from apps.common import add_months

        m = add_months(m, 1)
    return list(reversed(out))


class PeriodIn(Schema):
    year: int
    month: int = Field(ge=1, le=12)
    reason: str = ""


@router.post("/periods/close")
def close_period(request, data: PeriodIn):
    services.close_period(user=request.user, year=data.year, month=data.month)
    return {"ok": True}


@router.post("/periods/reopen")
def reopen_period(request, data: PeriodIn):
    services.reopen_period(user=request.user, year=data.year, month=data.month, reason=data.reason)
    return {"ok": True}


@router.get("/audit")
def audit_log(request, limit: int = 100):
    return [{"id": a.id, "at": a.created_at, "user": a.user.email if a.user else "Sistema", "action": a.action,
             "model": a.model, "object_id": a.object_id, "summary": a.summary, "data": a.data, "ip": a.ip}
            for a in AuditLog.objects.select_related("user")[: min(limit, 500)]]


# ---------------- Exportación ----------------


@router.get("/export/{report}")
def export(request, report: str, format: Literal["pdf", "xlsx"] = "pdf", start: date | None = None,
           end: date | None = None, compare: str = "previous", budget_id: int | None = None, status: str = "open",
           fixed: Decimal | None = None, price: Decimal | None = None, variable: Decimal | None = None,
           members: int | None = None, target: Decimal | None = None):
    if start and end and end < start:
        raise ServiceError("La fecha final no puede ser antes de la inicial.")
    doc = exports.build(report, {"start": start, "end": end, "compare": compare, "budget_id": budget_id,
                                 "status": status, "fixed": fixed, "price": price, "variable": variable,
                                 "members": members, "target": target})
    if format == "xlsx":
        data, ctype = exports.render_xlsx(doc), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        data, ctype = exports.render_pdf(doc), "application/pdf"
    name = f"baalam-{report.replace('_', '-')}-{today().isoformat()}.{format}"
    resp = HttpResponse(data, content_type=ctype)
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    resp["Cache-Control"] = "private, no-store"
    ledger.audit(request.user, "export", None, f"Exportó {doc.title} ({format.upper()}) · {doc.period}")
    return resp
