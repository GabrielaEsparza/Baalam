import json
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.test import Client, TestCase, override_settings

from apps.accounts.services import ServiceError, register, set_role
from apps.common import add_months, today
from apps.finance import ledger, reports
from apps.finance import services as fs
from apps.finance.ledger import month_end, month_start
from apps.finance.models import (
    AuditLog,
    Budget,
    FinancialPeriod,
    Income,
    JournalLine,
    LedgerAccount,
    MoneyAccount,
    Receivable,
)
from apps.memberships import services as ms
from apps.memberships.models import Payment, Plan

User = get_user_model()
OWNER = "baalamgymmz@gmail.com"
D = Decimal


def cat(name: str) -> LedgerAccount:
    return LedgerAccount.objects.get(name=name, is_category=True)


def cash() -> MoneyAccount:
    return MoneyAccount.objects.get(kind="cash")


def bank() -> MoneyAccount:
    return MoneyAccount.objects.get(kind="bank")


def line_amount(report: dict, key: str) -> Decimal:
    return D(next(r for r in report["rows"] if r["key"] == key)["amount"])


def flow_amount(report: dict, key: str) -> Decimal:
    for sec in report["sections"]:
        for ln in sec["lines"]:
            if ln["key"] == key:
                return D(ln["amount"])
    raise KeyError(key)


def make_user(email, role="member"):
    u = register(full_name=email.split("@")[0].title(), email=email, phone="5512345678", password="sentadilla-123")
    if role != "member":
        set_role(u, role)
    return u


class LedgerBalancedMixin:
    def assert_balanced(self):
        t = JournalLine.objects.aggregate(d=Sum("debit"), c=Sum("credit"))
        self.assertEqual(t["d"] or 0, t["c"] or 0)


# ---------------- Acceso ----------------


class ApiClient:
    def __init__(self, user=None):
        self.c = Client(enforce_csrf_checks=True)
        if user:
            self.c.force_login(user)
        self.c.get("/api/auth/csrf")

    def get(self, url, **params):
        return self.c.get(url, params)

    def post(self, url, data=None):
        return self.c.post(url, data=json.dumps(data or {}), content_type="application/json",
                           HTTP_X_CSRFTOKEN=self.c.cookies["csrftoken"].value)


@override_settings(FINANCE_EMAIL=OWNER)
class AccessTests(TestCase):
    def setUp(self):
        self.owner = make_user(OWNER, "admin")
        self.other_admin = make_user("melissa@baalam.mx", "admin")
        self.coach = make_user("coach@baalam.mx", "coach")
        self.member = make_user("ana@test.mx")
        self.lookalike = make_user("x" + OWNER, "admin")
        self.suffix = make_user("baalamgymmz@gmail.com.mx", "admin")

    def test_only_exact_email_gets_in(self):
        self.assertEqual(ApiClient(self.owner).get("/api/finance/access").status_code, 200)
        for u in (self.other_admin, self.coach, self.member, self.lookalike, self.suffix):
            self.assertEqual(ApiClient(u).get("/api/finance/dashboard").status_code, 403, u.email)

    def test_anonymous_is_401(self):
        self.assertEqual(ApiClient().get("/api/finance/dashboard").status_code, 401)

    def test_writes_rejected_for_others(self):
        body = {"concept": "Visita", "category_id": cat("Visitas individuales").id, "amount": "100",
                "recognized_on": str(today()), "method": "cash"}
        self.assertEqual(ApiClient(self.other_admin).post("/api/finance/incomes", body).status_code, 403)
        self.assertFalse(Income.objects.exists())
        r = ApiClient(self.owner).post("/api/finance/incomes", body)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(AuditLog.objects.filter(model="Income").exists())

    def test_owner_needs_staff_role(self):
        set_role(self.owner, "member")
        self.assertEqual(ApiClient(self.owner).get("/api/finance/access").status_code, 403)

    def test_features_flag(self):
        self.assertTrue(ApiClient(self.owner).get("/api/me").json()["features"]["finance"])
        self.assertFalse(ApiClient(self.other_admin).get("/api/me").json()["features"]["finance"])

    @override_settings(FINANCE_EMAIL="")
    def test_no_email_configured_blocks_everyone(self):
        self.assertEqual(ApiClient(self.owner).get("/api/finance/access").status_code, 403)

    def test_static_routes_not_shadowed(self):
        c = ApiClient(self.owner)
        r = c.post("/api/finance/incomes/sync-memberships")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json(), {"imported": 0})
        r = c.post("/api/finance/assets/depreciate")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(c.get("/api/finance/breakeven/simulate", fixed="30000", price="600", variable="100", members="50").json()["members_needed"], 60)

    def test_exports_pdf_and_xlsx(self):
        c = ApiClient(self.owner)
        t = today()
        for report in ("income_statement", "cash_flow", "incomes", "expenses", "receivables", "payables"):
            for fmt, magic in (("pdf", b"%PDF"), ("xlsx", b"PK")):
                r = c.get(f"/api/finance/export/{report}", format=fmt, start=str(month_start(t)), end=str(month_end(t)))
                self.assertEqual(r.status_code, 200, (report, fmt, r.content[:200]))
                self.assertTrue(r.content.startswith(magic), (report, fmt))
        r = c.get("/api/finance/export/breakeven", format="pdf", fixed="30000", price="600", variable="100", members="40")
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertEqual(ApiClient(self.other_admin).get("/api/finance/export/cash_flow", format="pdf").status_code, 403)


# ---------------- Ingresos, egresos y devengación ----------------


class IncomeExpenseTests(LedgerBalancedMixin, TestCase):
    def setUp(self):
        self.user = make_user(OWNER, "admin")
        self.t = today()
        self.m0, self.m1 = month_start(self.t), month_end(self.t)

    def test_cash_income_hits_pnl_and_cash_flow(self):
        fs.create_income(user=self.user, concept="Venta proteína", category_id=cat("Venta de suplementos").id,
                         amount="450.50", recognized_on=self.t, collected_on=self.t, method="cash")
        pnl = reports.income_statement(self.m0, self.m1)
        self.assertEqual(line_amount(pnl, "sales"), D("450.50"))
        cf = reports.cash_flow(self.m0, self.m1)
        self.assertEqual(flow_amount(cf, "op_sales"), D("450.50"))
        self.assertEqual(fs.money_balance(cash()), D("450.50"))
        self.assert_balanced()

    def test_idempotency_key_prevents_duplicates(self):
        for _ in range(3):
            fs.create_income(user=self.user, concept="Visita", category_id=cat("Visitas individuales").id, amount=80,
                             recognized_on=self.t, collected_on=self.t, method="cash", idempotency_key="abc-123")
        self.assertEqual(Income.objects.count(), 1)
        self.assertEqual(fs.money_balance(cash()), D("80.00"))

    def test_prepaid_expense_recognized_over_time(self):
        start = month_start(self.t)
        end = add_months(start, 12) - timedelta(days=1)
        fs.create_expense(user=self.user, concept="Seguro anual", category_id=cat("Seguros").id, amount="12000",
                          recognized_on=start, service_end=end, paid_on=min(start, self.t), method="transfer",
                          money_account_id=bank().id)
        pnl = reports.pnl_values(self.m0, self.m1)
        self.assertLess(pnl["opex"], D("12000"))
        self.assertGreater(pnl["opex"], 0)
        whole = reports.pnl_values(start, end)
        self.assertEqual(whole["opex"], D("12000.00"))
        cf = reports.cash_flow(self.m0, self.m1)
        self.assertEqual(D(cf["outflows"]), D("12000.00"))
        self.assert_balanced()

    def test_cancel_uses_reversal_not_delete(self):
        inc = fs.create_income(user=self.user, concept="Clase", category_id=cat("Clases grupales").id, amount=200,
                               recognized_on=self.t, collected_on=self.t, method="cash")
        n = JournalLine.objects.count()
        fs.cancel_income(inc, user=self.user, reason="Capturado por error")
        self.assertGreater(JournalLine.objects.count(), n)  # se agregan líneas, nada se borra
        self.assertEqual(reports.pnl_values(self.m0, self.m1)["revenue"], 0)
        self.assertEqual(fs.money_balance(cash()), 0)
        self.assert_balanced()

    def test_invalid_amounts_rejected(self):
        with self.assertRaises(ServiceError):
            fs.create_income(user=self.user, concept="x", category_id=cat("Otros ingresos").id, amount=0,
                             recognized_on=self.t)
        with self.assertRaises(ServiceError):
            fs.create_income(user=self.user, concept="x", category_id=cat("Renta").id, amount=10, recognized_on=self.t)

    def test_custom_category_can_be_deactivated(self):
        c = fs.save_category(user=self.user, category_id=None, name="Lavandería", type_="expense",
                             line="maintenance", classification="variable", active=True)
        fs.save_category(user=self.user, category_id=c.id, name="Lavandería", type_="expense", line="maintenance",
                         classification="variable", active=False)
        with self.assertRaises(ServiceError):
            fs.create_expense(user=self.user, concept="Toallas", category_id=c.id, amount=50, recognized_on=self.t)

    def test_recurring_expense_not_duplicated(self):
        start = add_months(month_start(self.t), -2)
        fs.save_recurring(user=self.user, recurring_id=None, concept="Renta del local", category_id=cat("Renta").id,
                          amount="15000", supplier="Arrendador", frequency="monthly", start_date=start, end_date=None,
                          notes="", active=True)
        n = fs.Expense.objects.count()
        self.assertEqual(n, 3)
        fs.generate_recurring()
        fs.generate_recurring()
        self.assertEqual(fs.Expense.objects.count(), 3)
        self.assertEqual(D(reports.payables()["total"]), D("45000.00"))


# ---------------- Membresías ----------------


class MembershipIntegrationTests(LedgerBalancedMixin, TestCase):
    def setUp(self):
        self.coach = make_user(OWNER, "admin")
        self.member = make_user("ana@test.mx")
        self.monthly = Plan.objects.create(name="Mensual", price_mxn=600, duration_months=1)
        self.annual = Plan.objects.create(name="Anual", price_mxn=6000, duration_months=12)
        self.t = today()

    def pay(self, plan, amount=None):
        return ms.register_payment(member=self.member, plan=plan, amount_mxn=D(amount or plan.price_mxn), method="cash",
                                   registered_by=self.coach)

    def test_payment_creates_income_once(self):
        p = self.pay(self.monthly)
        self.assertEqual(Income.objects.filter(payment_ref=p.id).count(), 1)
        self.assertEqual(fs.sync_membership_payments(), 0)
        self.assertEqual(Income.objects.count(), 1)
        self.assertEqual(cat("Mensualidades").id, Income.objects.get().category_id)
        p2 = self.pay(self.monthly)
        self.assertEqual(Income.objects.get(payment_ref=p2.id).category.name, "Renovaciones")

    def test_annual_prepaid_recognized_monthly(self):
        self.pay(self.annual)
        m0, m1 = month_start(self.t), month_end(self.t)
        month_rev = reports.pnl_values(m0, m1)["revenue"]
        self.assertLess(month_rev, D("6000"))
        cf = reports.cash_flow(m0, m1)
        self.assertEqual(flow_amount(cf, "op_memberships"), D("6000.00"))  # el dinero sí entró completo
        year = reports.pnl_values(m0, add_months(m0, 13))["revenue"]
        self.assertEqual(year, D("6000.00"))
        deferred = ledger.balance(ledger.acct("deferred"), upto=m1)
        self.assertEqual(-deferred, D("6000.00") - month_rev)  # lo no devengado queda como anticipo
        self.assert_balanced()

    def test_delete_payment_reverses(self):
        p = self.pay(self.monthly)
        ms.delete_payment(p.id, by=self.coach)
        self.assertFalse(Payment.objects.filter(id=p.id).exists())
        self.assertEqual(Income.objects.get(payment_ref=p.id).status, "cancelled")
        self.assertEqual(fs.money_balance(cash()), 0)
        self.assert_balanced()

    def test_payment_settles_open_membership_receivable(self):
        inc = fs.create_income(user=self.coach, concept="Mensualidad acordada", category_id=cat("Mensualidades").id,
                               amount="600", recognized_on=self.t, customer_id=self.member.id)
        rec = inc.receivable
        self.pay(self.monthly)
        rec.refresh_from_db()
        self.assertEqual(rec.status, Receivable.Status.PAID)
        # El ingreso ya estaba reconocido: no se vuelve a reconocer.
        self.assertEqual(Income.objects.filter(status="active").count(), 1)
        self.assertEqual(reports.pnl_values(month_start(self.t), month_end(self.t))["revenue"], D("600.00"))
        self.assertEqual(fs.money_balance(cash()), D("600.00"))
        self.assert_balanced()

    def test_expired_membership_is_not_debt(self):
        self.pay(self.monthly)
        ms.remove_membership(ms.current_membership(self.member))
        self.assertEqual(Receivable.objects.count(), 0)


# ---------------- Cuentas por cobrar y pagar ----------------


class ReceivablePayableTests(LedgerBalancedMixin, TestCase):
    def setUp(self):
        self.user = make_user(OWNER, "admin")
        self.t = today()

    def test_partial_payments_and_overdue(self):
        inc = fs.create_income(user=self.user, concept="Entrenamiento personal x10", customer_name="Diego",
                               category_id=cat("Entrenamientos personalizados").id, amount="3000",
                               recognized_on=self.t - timedelta(days=45), due_on=self.t - timedelta(days=40))
        rec = inc.receivable
        row = reports.receivable_row(rec)
        self.assertEqual(row["status"], "overdue")
        self.assertEqual(row["days_overdue"], 40)
        fs.add_receivable_payment(rec, user=self.user, amount="1000", on=self.t, method="cash")
        rec.refresh_from_db()
        self.assertEqual(rec.status, "partial")
        self.assertEqual(fs.receivable_balance(rec), D("2000.00"))
        aging = {a["key"]: D(a["amount"]) for a in reports.receivables()["aging"]}
        self.assertEqual(aging["d60"], D("2000.00"))
        with self.assertRaises(ServiceError):
            fs.add_receivable_payment(rec, user=self.user, amount="2500", on=self.t, method="cash")
        fs.add_receivable_payment(rec, user=self.user, amount="200", on=self.t, kind="discount", notes="Autorizó Melissa")
        fs.add_receivable_payment(rec, user=self.user, amount="1800", on=self.t, method="transfer", money_account_id=bank().id)
        rec.refresh_from_db()
        self.assertEqual(rec.status, "paid")
        # Estado de resultados: 3000 de ingreso − 200 de descuento; flujo: solo lo cobrado.
        whole = reports.pnl_values(self.t - timedelta(days=60), self.t)
        self.assertEqual(whole["revenue"], D("2800.00"))
        cf = reports.cash_flow(self.t - timedelta(days=60), self.t)
        self.assertEqual(flow_amount(cf, "op_sales"), D("2800.00"))
        self.assert_balanced()

    def test_cancel_receivable_justified(self):
        inc = fs.create_income(user=self.user, concept="Visita", category_id=cat("Visitas individuales").id,
                               amount="100", recognized_on=self.t)
        fs.cancel_receivable(inc.receivable, user=self.user, reason="Cliente no regresó, se condona")
        self.assertEqual(D(reports.receivables()["total"]), 0)
        self.assertEqual(reports.pnl_values(self.t, self.t)["revenue"], 0)
        self.assert_balanced()

    def test_payable_payment_does_not_duplicate_expense(self):
        exp = fs.create_expense(user=self.user, concept="Recibo de luz", category_id=cat("Electricidad").id,
                                amount="2500", recognized_on=self.t, due_on=self.t + timedelta(days=10))
        pb = exp.payable
        fs.pay_payable(pb, user=self.user, amount="1000", on=self.t, method="transfer", money_account_id=bank().id)
        pb.refresh_from_db()
        self.assertEqual(pb.status, "partial")
        fs.pay_payable(pb, user=self.user, amount="1500", on=self.t, method="transfer", money_account_id=bank().id)
        pb.refresh_from_db()
        self.assertEqual(pb.status, "paid")
        pnl = reports.pnl_values(month_start(self.t), month_end(self.t))
        self.assertEqual(pnl["opex"], D("2500.00"))
        cf = reports.cash_flow(month_start(self.t), month_end(self.t))
        self.assertEqual(flow_amount(cf, "op_services"), D("-2500.00"))
        self.assert_balanced()


# ---------------- Caja y bancos ----------------


class CashTests(LedgerBalancedMixin, TestCase):
    def setUp(self):
        self.user = make_user(OWNER, "admin")
        self.t = today()

    def test_transfer_is_not_income_nor_expense(self):
        fs.create_cash_movement(user=self.user, kind="opening", on=self.t, amount="5000", account_id=cash().id)
        fs.create_cash_movement(user=self.user, kind="transfer", on=self.t, amount="3000", account_id=cash().id,
                                to_account_id=bank().id)
        cf = reports.cash_flow(month_start(self.t), month_end(self.t))
        self.assertEqual(D(cf["inflows"]), 0)
        self.assertEqual(D(cf["outflows"]), 0)
        self.assertEqual(D(cf["closing"]), D("5000.00"))
        self.assertEqual(fs.money_balance(bank()), D("3000.00"))
        self.assertEqual(reports.pnl_values(month_start(self.t), month_end(self.t))["revenue"], 0)

    def test_financing_is_not_income(self):
        fs.create_cash_movement(user=self.user, kind="loan_in", on=self.t, amount="50000", account_id=bank().id,
                                description="Préstamo bancario")
        fs.create_cash_movement(user=self.user, kind="contribution", on=self.t, amount="10000", account_id=bank().id)
        pnl = reports.pnl_values(month_start(self.t), month_end(self.t))
        self.assertEqual(pnl["revenue"], 0)
        cf = reports.cash_flow(month_start(self.t), month_end(self.t))
        self.assertEqual(flow_amount(cf, "fin_loan_in"), D("50000.00"))
        self.assertEqual(flow_amount(cf, "fin_contribution"), D("10000.00"))

    def test_reconciliation_and_adjustment(self):
        fs.create_cash_movement(user=self.user, kind="opening", on=self.t, amount="1000", account_id=cash().id)
        chk = fs.create_balance_check(user=self.user, kind="count", account_id=cash().id, on=self.t,
                                      actual_balance="950", notes="Faltante en corte", adjust=True)
        self.assertEqual(chk.difference, D("-50.00"))
        self.assertEqual(fs.money_balance(cash()), D("950.00"))
        ok = fs.create_balance_check(user=self.user, kind="reconciliation", account_id=cash().id, on=self.t,
                                     actual_balance="950")
        self.assertEqual(ok.difference, 0)
        with self.assertRaises(ServiceError):
            fs.create_cash_movement(user=self.user, kind="adjustment_in", on=self.t, amount="10", account_id=cash().id)
        self.assert_balanced()


# ---------------- Activos, periodos, presupuestos, punto de equilibrio ----------------


class AssetPeriodBudgetTests(LedgerBalancedMixin, TestCase):
    def setUp(self):
        self.user = make_user(OWNER, "admin")
        self.t = today()

    def test_asset_purchase_is_not_expense_and_depreciates(self):
        acquired = add_months(month_start(self.t), -3)
        fs.create_cash_movement(user=self.user, kind="opening", on=acquired, amount="20000", account_id=bank().id)
        a = fs.create_asset(user=self.user, name="Caminadora", category="machine", acquired_on=acquired, cost="12000",
                            residual_value="0", useful_life_months=12, funding="cash", money_account_id=bank().id)
        pnl_buy = reports.pnl_values(month_start(acquired), month_end(acquired))
        self.assertEqual(pnl_buy["opex"], 0)  # comprar no es gasto del mes
        cf = reports.cash_flow(month_start(acquired), month_end(acquired))
        self.assertEqual(flow_amount(cf, "inv_machinery"), D("-12000.00"))
        self.assertEqual(fs.post_depreciation(), 2)  # 2 meses terminados después de la compra
        self.assertEqual(fs.post_depreciation(), 0)  # idempotente
        self.assertEqual(fs.accumulated_depreciation(a), D("2000.00"))
        m = add_months(month_start(acquired), 1)
        self.assertEqual(reports.pnl_values(m, month_end(m))["lines"]["depreciation"], D("1000.00"))
        fs.dispose_asset(a, user=self.user, on=self.t, sale_amount="9000", money_account_id=bank().id, reason="Venta")
        self.assert_balanced()

    def test_closed_period_blocks_changes(self):
        prev = month_start(self.t) - timedelta(days=1)
        inc = fs.create_income(user=self.user, concept="Visita", category_id=cat("Visitas individuales").id,
                               amount="100", recognized_on=prev, collected_on=prev, method="cash")
        fs.close_period(user=self.user, year=prev.year, month=prev.month)
        self.assertTrue(FinancialPeriod.objects.get(year=prev.year, month=prev.month).closed)
        with self.assertRaises(ServiceError):
            fs.create_income(user=self.user, concept="Otra", category_id=cat("Visitas individuales").id, amount="1",
                             recognized_on=prev, collected_on=prev, method="cash")
        fs.cancel_income(inc, user=self.user, reason="Error de captura")
        # El mes cerrado no cambia; la reversión cae en el periodo abierto.
        self.assertEqual(reports.pnl_values(month_start(prev), prev)["revenue"], D("100.00"))
        self.assertEqual(reports.pnl_values(month_start(self.t), month_end(self.t))["revenue"], D("-100.00"))
        with self.assertRaises(ServiceError):
            fs.close_period(user=self.user, year=self.t.year, month=self.t.month)
        self.assert_balanced()

    def test_budget_vs_actual(self):
        t = self.t
        b = fs.create_budget(user=self.user, year=t.year, month=t.month, scenario="base", notes="", items=[
            {"category_id": cat("Electricidad").id, "amount": "1000"},
            {"category_id": cat("Mensualidades").id, "amount": "10000"},
        ])
        fs.create_expense(user=self.user, concept="Luz", category_id=cat("Electricidad").id, amount="1200",
                          recognized_on=t, paid_on=t, method="cash", money_account_id=cash().id)
        fs.create_income(user=self.user, concept="Mensualidades", category_id=cat("Mensualidades").id, amount="11000",
                         recognized_on=t, collected_on=t, method="cash")
        r = reports.budget_comparison(b)
        rows = {x["category"]: x for x in r["rows"]}
        self.assertEqual(rows["Electricidad"]["status"], "excedido")
        self.assertFalse(rows["Electricidad"]["favorable"])
        self.assertEqual(rows["Mensualidades"]["status"], "meta_cumplida")
        self.assertTrue(rows["Mensualidades"]["favorable"])
        self.assertEqual(rows["Electricidad"]["used_pct"], 120.0)
        opt = fs.duplicate_budget(b, user=self.user, year=t.year, month=t.month, scenario="optimistic",
                                  income_pct=10, expense_pct=-5)
        amounts = {i.category.name: i.amount for i in opt.items.select_related("category")}
        self.assertEqual(amounts["Mensualidades"], D("11000.00"))
        self.assertEqual(amounts["Electricidad"], D("950.00"))
        past = Budget(year=t.year - 2, month=1, scenario="base")
        with self.assertRaises(ServiceError):
            fs._budget_editable(past)

    def test_breakeven(self):
        r = reports.breakeven(30000, 600, 100, 50, 5000)
        self.assertEqual(r["contribution"], "500.00")
        self.assertEqual(r["members_needed"], 60)
        self.assertEqual(r["gap"], -10)
        self.assertEqual(r["members_for_target"], 70)
        self.assertEqual(r["estimated_profit"], "-5000.00")
        self.assertEqual(reports.breakeven(30001, 600, 100, 50)["members_needed"], 61)  # redondea hacia arriba
        bad = reports.breakeven(30000, 300, 300, 50)
        self.assertFalse(bad["reachable"])
        self.assertIsNone(bad["members_needed"])

    def test_split_by_month_is_exact(self):
        parts = ledger.split_by_month(D("1000"), date(2026, 1, 15), date(2026, 4, 14))
        self.assertEqual(sum(a for _, a in parts), D("1000.00"))
        self.assertEqual(len(parts), 4)

    def test_income_statement_marks_preliminary(self):
        r = reports.income_statement(month_start(self.t), month_end(self.t))
        self.assertTrue(r["preliminary"])
        self.assertTrue(any("impuestos" in w.lower() for w in r["warnings"]))
