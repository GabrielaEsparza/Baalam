"""Finanzas internas de BÁALAM GYM (no es contabilidad fiscal certificada).

Todo importe vive en el libro diario (JournalEntry / JournalLine) con partida doble:
los documentos (ingresos, egresos, cobros, pagos, activos, movimientos de caja) generan
pólizas, y TODOS los reportes se calculan a partir de esas pólizas. Nada se borra:
se cancela con una póliza de reversión.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.accounts.models import TimeStamped

MONEY = {"max_digits": 14, "decimal_places": 2}


class Method(models.TextChoices):
    CASH = "cash", "Efectivo"
    TRANSFER = "transfer", "Transferencia"
    CARD = "card", "Tarjeta"
    OTHER = "other", "Otro"


class DocStatus(models.TextChoices):
    ACTIVE = "active", "Vigente"
    CANCELLED = "cancelled", "Cancelado"


class LedgerAccount(TimeStamped):
    """Catálogo de cuentas. Las de ingreso/egreso marcadas `is_category` son las categorías que se
    eligen al registrar; `line` decide en qué renglón del estado de resultados caen."""

    class Type(models.TextChoices):
        ASSET = "asset", "Activo"
        LIABILITY = "liability", "Pasivo"
        EQUITY = "equity", "Capital"
        INCOME = "income", "Ingreso"
        EXPENSE = "expense", "Gasto"

    class Line(models.TextChoices):
        # Estado de resultados: ingresos
        MEMBERSHIPS = "memberships", "Ingresos por mensualidades"
        SIGNUPS = "signups", "Ingresos por inscripciones"
        SERVICES = "services", "Ingresos por servicios"
        SALES = "sales", "Ingresos por ventas"
        OTHER_INCOME = "other_income", "Otros ingresos operativos"
        DISCOUNTS = "discounts", "Descuentos y devoluciones"
        # Costos
        COGS = "cogs", "Costo de mercancías vendidas"
        DIRECT_COSTS = "direct_costs", "Costos directos de los servicios"
        # Gastos operativos
        RENT = "rent", "Renta"
        PAYROLL = "payroll", "Nómina"
        UTILITIES = "utilities", "Servicios"
        MAINTENANCE = "maintenance", "Mantenimiento"
        ADVERTISING = "advertising", "Publicidad"
        ADMIN = "admin", "Administración"
        DEPRECIATION = "depreciation", "Depreciación"
        OTHER_OPEX = "other_opex", "Otros gastos operativos"
        # Resultado financiero e impuestos
        INTEREST_EXPENSE = "interest_expense", "Intereses pagados"
        INTEREST_INCOME = "interest_income", "Intereses ganados"
        OTHER_FINANCIAL = "other_financial", "Otros ingresos o gastos financieros"
        TAXES = "taxes", "Impuestos"
        # Balance
        CASH = "cash", "Caja y bancos"
        RECEIVABLE = "receivable", "Cuentas por cobrar"
        PREPAID = "prepaid", "Pagos anticipados"
        FIXED_ASSET = "fixed_asset", "Activo fijo"
        ACCUM_DEPRECIATION = "accum_depreciation", "Depreciación acumulada"
        PAYABLE = "payable", "Cuentas por pagar"
        DEFERRED = "deferred", "Ingresos cobrados por anticipado"
        LOANS = "loans", "Préstamos"
        EQUITY = "equity", "Capital"

    class Classification(models.TextChoices):
        FIXED = "fixed", "Fijo"
        VARIABLE = "variable", "Variable"
        NONE = "", "—"

    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=80)
    type = models.CharField(max_length=10, choices=Type.choices)
    line = models.CharField(max_length=20, choices=Line.choices)
    classification = models.CharField(max_length=8, choices=Classification.choices, blank=True, default="")
    is_category = models.BooleanField(default=False, help_text="Se puede elegir al registrar ingresos/egresos")
    system_key = models.CharField(max_length=30, unique=True, null=True, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        verbose_name = "cuenta contable"
        verbose_name_plural = "catálogo de cuentas"

    def __str__(self):
        return f"{self.code} {self.name}"


class MoneyAccount(TimeStamped):
    """Caja y bancos: cada una tiene su propia cuenta de activo en el catálogo."""

    class Kind(models.TextChoices):
        CASH = "cash", "Caja de efectivo"
        BANK = "bank", "Cuenta bancaria"
        TERMINAL = "terminal", "Terminal bancaria"
        OTHER = "other", "Otra"

    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    ledger = models.OneToOneField(LedgerAccount, on_delete=models.PROTECT, related_name="money_account")
    notes = models.CharField(max_length=200, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["id"]
        verbose_name = "caja o banco"
        verbose_name_plural = "cajas y bancos"

    def __str__(self):
        return self.name


class FinancialPeriod(TimeStamped):
    """Un mes. Cerrado = no se aceptan movimientos con fecha en ese mes."""

    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    closed = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-year", "-month"]
        constraints = [models.UniqueConstraint(fields=["year", "month"], name="fin_period_unique")]
        verbose_name = "periodo financiero"


class JournalEntry(models.Model):
    """Póliza. Inmutable una vez creada; se corrige con otra póliza (reversal_of)."""

    class Source(models.TextChoices):
        INCOME = "income", "Ingreso"
        EXPENSE = "expense", "Egreso"
        RECEIVABLE_PAYMENT = "receivable_payment", "Cobro"
        PAYABLE_PAYMENT = "payable_payment", "Pago"
        RECEIVABLE_CANCEL = "receivable_cancel", "Cancelación de cuenta por cobrar"
        CASH = "cash", "Movimiento de caja"
        ASSET = "asset", "Activo fijo"
        DEPRECIATION = "depreciation", "Depreciación"
        REVERSAL = "reversal", "Reversión"

    date = models.DateField(db_index=True)
    memo = models.CharField(max_length=200)
    source = models.CharField(max_length=20, choices=Source.choices)
    source_id = models.PositiveBigIntegerField(null=True, blank=True)
    # Clasificación para el flujo de efectivo (método directo); vacío = sin efecto en caja.
    cash_flow = models.CharField(max_length=24, blank=True, default="")
    reversal_of = models.OneToOneField("self", on_delete=models.PROTECT, null=True, blank=True, related_name="reversed_by")
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["source", "source_id"])]
        verbose_name = "póliza"

    def __str__(self):
        return f"#{self.id} {self.date} {self.memo}"


class JournalLine(models.Model):
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="lines")
    debit = models.DecimalField(default=0, **MONEY)
    credit = models.DecimalField(default=0, **MONEY)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(debit__gte=0, credit__gte=0) & (Q(debit=0) | Q(credit=0)), name="fin_line_one_side"
            )
        ]
        verbose_name = "renglón de póliza"


class Attachment(models.Model):
    """Comprobante o factura. Solo se descarga por la API de finanzas (con permiso)."""

    file = models.FileField(upload_to="finance/")
    name = models.CharField(max_length=200)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class Income(TimeStamped):
    """Ingreso devengado. Si el servicio abarca varios meses (service_end), se reconoce prorrateado."""

    concept = models.CharField(max_length=120)
    category = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="incomes")
    amount = models.DecimalField(**MONEY)
    recognized_on = models.DateField(help_text="Fecha (o inicio del servicio) en que se devenga")
    service_end = models.DateField(null=True, blank=True, help_text="Fin del servicio para prorratear")
    collected_on = models.DateField(null=True, blank=True)
    due_on = models.DateField(null=True, blank=True)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    customer_name = models.CharField(max_length=120, blank=True)
    method = models.CharField(max_length=10, choices=Method.choices, blank=True)
    money_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    reference = models.CharField(max_length=80, blank=True)
    description = models.CharField(max_length=300, blank=True)
    attachment = models.ForeignKey(Attachment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    status = models.CharField(max_length=10, choices=DocStatus.choices, default=DocStatus.ACTIVE)
    cancel_reason = models.CharField(max_length=200, blank=True)
    # Integración con membresías: un pago registrado en la ficha del miembro = un ingreso aquí.
    payment = models.OneToOneField(
        "memberships.Payment", on_delete=models.SET_NULL, null=True, blank=True, related_name="finance_income"
    )
    payment_ref = models.PositiveBigIntegerField(null=True, blank=True, unique=True)
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)

    class Meta:
        ordering = ["-recognized_on", "-id"]
        verbose_name = "ingreso"


class RecurringExpense(TimeStamped):
    class Frequency(models.TextChoices):
        WEEKLY = "weekly", "Semanal"
        MONTHLY = "monthly", "Mensual"
        QUARTERLY = "quarterly", "Trimestral"
        YEARLY = "yearly", "Anual"

    concept = models.CharField(max_length=120)
    category = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(**MONEY)
    supplier = models.CharField(max_length=120, blank=True)
    frequency = models.CharField(max_length=10, choices=Frequency.choices)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["concept"]
        verbose_name = "gasto recurrente"


class Expense(TimeStamped):
    concept = models.CharField(max_length=120)
    category = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="expenses")
    amount = models.DecimalField(**MONEY)
    recognized_on = models.DateField()
    service_end = models.DateField(null=True, blank=True, help_text="Fin del periodo cubierto para prorratear")
    paid_on = models.DateField(null=True, blank=True)
    due_on = models.DateField(null=True, blank=True)
    supplier = models.CharField(max_length=120, blank=True)
    method = models.CharField(max_length=10, choices=Method.choices, blank=True)
    money_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    reference = models.CharField(max_length=80, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    attachment = models.ForeignKey(Attachment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    recurring = models.ForeignKey(RecurringExpense, on_delete=models.PROTECT, null=True, blank=True, related_name="expenses")
    status = models.CharField(max_length=10, choices=DocStatus.choices, default=DocStatus.ACTIVE)
    cancel_reason = models.CharField(max_length=200, blank=True)
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)

    class Meta:
        ordering = ["-recognized_on", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["recurring", "recognized_on"], condition=Q(recurring__isnull=False), name="fin_recurring_once"
            )
        ]
        verbose_name = "egreso"


class FixedAsset(TimeStamped):
    class Category(models.TextChoices):
        MACHINE = "machine", "Máquinas"
        EQUIPMENT = "equipment", "Equipos de entrenamiento"
        FURNITURE = "furniture", "Mobiliario"
        COMPUTER = "computer", "Computadoras"
        FACILITIES = "facilities", "Equipamiento de instalaciones / remodelación"

    class Funding(models.TextChoices):
        CASH = "cash", "Pagado de caja o banco"
        CREDIT = "credit", "A crédito (cuenta por pagar)"
        EXISTING = "existing", "Ya era del gym (saldo inicial)"

    class Status(models.TextChoices):
        ACTIVE = "active", "En uso"
        DISPOSED = "disposed", "Vendido o dado de baja"
        CANCELLED = "cancelled", "Cancelado"

    name = models.CharField(max_length=120)
    category = models.CharField(max_length=12, choices=Category.choices)
    acquired_on = models.DateField()
    cost = models.DecimalField(**MONEY)
    residual_value = models.DecimalField(default=0, **MONEY)
    useful_life_months = models.PositiveSmallIntegerField()
    method = models.CharField(max_length=20, default="straight_line", editable=False)
    funding = models.CharField(max_length=10, choices=Funding.choices, default=Funding.CASH)
    money_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    supplier = models.CharField(max_length=120, blank=True)
    due_on = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    attachment = models.ForeignKey(Attachment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    disposed_on = models.DateField(null=True, blank=True)
    sale_amount = models.DecimalField(null=True, blank=True, **MONEY)
    cancel_reason = models.CharField(max_length=200, blank=True)
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)

    class Meta:
        ordering = ["-acquired_on", "-id"]
        verbose_name = "activo fijo"
        verbose_name_plural = "activos fijos"


class DepreciationEntry(models.Model):
    asset = models.ForeignKey(FixedAsset, on_delete=models.PROTECT, related_name="depreciations")
    month = models.DateField(help_text="Primer día del mes depreciado")
    amount = models.DecimalField(**MONEY)
    entry = models.OneToOneField(JournalEntry, on_delete=models.PROTECT, related_name="+")
    reversed = models.BooleanField(default=False)

    class Meta:
        ordering = ["month"]
        constraints = [
            models.UniqueConstraint(fields=["asset", "month"], condition=Q(reversed=False), name="fin_dep_once")
        ]


class Receivable(TimeStamped):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendiente"
        PARTIAL = "partial", "Parcialmente pagada"
        PAID = "paid", "Pagada"
        CANCELLED = "cancelled", "Cancelada"

    income = models.OneToOneField(Income, on_delete=models.PROTECT, related_name="receivable")
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    customer_name = models.CharField(max_length=120, blank=True)
    concept = models.CharField(max_length=120)
    original_amount = models.DecimalField(**MONEY)
    issued_on = models.DateField()
    due_on = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    cancel_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["due_on", "id"]
        verbose_name = "cuenta por cobrar"
        verbose_name_plural = "cuentas por cobrar"


class ReceivablePayment(TimeStamped):
    class Kind(models.TextChoices):
        PAYMENT = "payment", "Abono"
        DISCOUNT = "discount", "Descuento autorizado"

    receivable = models.ForeignKey(Receivable, on_delete=models.PROTECT, related_name="payments")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.PAYMENT)
    amount = models.DecimalField(**MONEY)
    date = models.DateField()
    method = models.CharField(max_length=10, choices=Method.choices, blank=True)
    money_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    reference = models.CharField(max_length=80, blank=True)
    notes = models.CharField(max_length=200, blank=True)
    membership_payment_ref = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=10, choices=DocStatus.choices, default=DocStatus.ACTIVE)
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)

    class Meta:
        ordering = ["date", "id"]


class Payable(TimeStamped):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendiente"
        PARTIAL = "partial", "Parcialmente pagada"
        PAID = "paid", "Pagada"
        CANCELLED = "cancelled", "Cancelada"

    expense = models.OneToOneField(Expense, on_delete=models.PROTECT, null=True, blank=True, related_name="payable")
    asset = models.OneToOneField(FixedAsset, on_delete=models.PROTECT, null=True, blank=True, related_name="payable")
    supplier = models.CharField(max_length=120, blank=True)
    concept = models.CharField(max_length=120)
    category = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    original_amount = models.DecimalField(**MONEY)
    issued_on = models.DateField()
    due_on = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    cancel_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["due_on", "id"]
        verbose_name = "cuenta por pagar"
        verbose_name_plural = "cuentas por pagar"


class PayablePayment(TimeStamped):
    payable = models.ForeignKey(Payable, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(**MONEY)
    date = models.DateField()
    method = models.CharField(max_length=10, choices=Method.choices, blank=True)
    money_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=80, blank=True)
    notes = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=DocStatus.choices, default=DocStatus.ACTIVE)
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)

    class Meta:
        ordering = ["date", "id"]


class CashMovement(TimeStamped):
    """Movimientos de caja y bancos que no son ingresos ni egresos del resultado."""

    class Kind(models.TextChoices):
        OPENING = "opening", "Saldo inicial"
        TRANSFER = "transfer", "Transferencia entre cuentas propias"
        ADJUSTMENT_IN = "adjustment_in", "Ajuste: sobrante"
        ADJUSTMENT_OUT = "adjustment_out", "Ajuste: faltante"
        LOAN_IN = "loan_in", "Préstamo recibido"
        LOAN_PAYMENT = "loan_payment", "Pago de capital de préstamo"
        CONTRIBUTION = "contribution", "Aportación de socios"
        WITHDRAWAL = "withdrawal", "Retiro del propietario"
        DISTRIBUTION = "distribution", "Distribución de utilidades"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    date = models.DateField()
    amount = models.DecimalField(**MONEY)
    account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, related_name="movements")
    to_account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    description = models.CharField(max_length=200, blank=True)
    reference = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=10, choices=DocStatus.choices, default=DocStatus.ACTIVE)
    cancel_reason = models.CharField(max_length=200, blank=True)
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    idempotency_key = models.CharField(max_length=80, unique=True, null=True, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "movimiento de caja"


class BalanceCheck(TimeStamped):
    """Corte de caja (conteo físico) o conciliación bancaria (contra el estado de cuenta)."""

    class Kind(models.TextChoices):
        COUNT = "count", "Corte de caja"
        RECONCILIATION = "reconciliation", "Conciliación"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    account = models.ForeignKey(MoneyAccount, on_delete=models.PROTECT, related_name="checks")
    date = models.DateField()
    book_balance = models.DecimalField(**MONEY)
    actual_balance = models.DecimalField(**MONEY)
    difference = models.DecimalField(**MONEY)
    notes = models.CharField(max_length=300, blank=True)
    adjustment = models.OneToOneField(CashMovement, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["-date", "-id"]


class Budget(TimeStamped):
    class Scenario(models.TextChoices):
        BASE = "base", "Base"
        OPTIMISTIC = "optimistic", "Optimista"
        CONSERVATIVE = "conservative", "Conservador"
        PESSIMISTIC = "pessimistic", "Pesimista"

    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Vacío = presupuesto anual")
    scenario = models.CharField(max_length=12, choices=Scenario.choices, default=Scenario.BASE)
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-year", "-month", "scenario"]
        constraints = [
            models.UniqueConstraint(fields=["year", "month", "scenario"], name="fin_budget_unique"),
            models.UniqueConstraint(
                fields=["year", "scenario"], condition=Q(month__isnull=True), name="fin_budget_annual_unique"
            ),
        ]
        verbose_name = "presupuesto"


class BudgetItem(models.Model):
    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="items")
    category = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(**MONEY)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["budget", "category"], name="fin_budget_item_unique")]


class FinanceSettings(TimeStamped):
    """Una sola fila: cuentas por defecto para los pagos de membresía y supuestos del simulador."""

    cash_account = models.ForeignKey(MoneyAccount, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    transfer_account = models.ForeignKey(MoneyAccount, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    card_account = models.ForeignKey(MoneyAccount, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    other_account = models.ForeignKey(MoneyAccount, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    variable_cost_per_member = models.DecimalField(null=True, blank=True, **MONEY)
    receivable_days = models.PositiveSmallIntegerField(default=7, help_text="Plazo por defecto para cobrar")

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> "FinanceSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class AuditLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    action = models.CharField(max_length=40)
    model = models.CharField(max_length=40)
    object_id = models.PositiveBigIntegerField(null=True, blank=True)
    summary = models.CharField(max_length=300)
    data = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "bitácora financiera"
