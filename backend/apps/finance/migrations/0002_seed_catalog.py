"""Catálogo de cuentas, categorías iniciales y cajas por defecto (sin saldos ni movimientos)."""
from django.db import migrations

# (código, nombre, tipo, renglón, clasificación, es_categoría, llave_sistema)
ACCOUNTS = [
    # Activo
    ("1201", "Cuentas por cobrar", "asset", "receivable", "", False, "receivable"),
    ("1301", "Pagos anticipados", "asset", "prepaid", "", False, "prepaid"),
    ("1501", "Maquinaria, equipo y mobiliario", "asset", "fixed_asset", "", False, "fixed_assets"),
    ("1591", "Depreciación acumulada", "asset", "accum_depreciation", "", False, "accum_depreciation"),
    # Pasivo
    ("2101", "Cuentas por pagar", "liability", "payable", "", False, "payable"),
    ("2201", "Anticipos de clientes (ingresos cobrados por anticipado)", "liability", "deferred", "", False, "deferred"),
    ("2301", "Préstamos por pagar", "liability", "loans", "", False, "loans"),
    # Capital
    ("3101", "Aportaciones de socios", "equity", "equity", "", False, "capital"),
    ("3201", "Retiros del propietario", "equity", "equity", "", False, "draws"),
    ("3301", "Distribución de utilidades", "equity", "equity", "", False, "distributions"),
    ("3901", "Saldos iniciales", "equity", "equity", "", False, "opening"),
    # Ingresos
    ("4101", "Mensualidades", "income", "memberships", "", True, "inc_memberships"),
    ("4102", "Renovaciones", "income", "memberships", "", True, "inc_renewals"),
    ("4103", "Inscripciones", "income", "signups", "", True, "inc_signups"),
    ("4201", "Visitas individuales", "income", "services", "", True, None),
    ("4202", "Entrenamientos personalizados", "income", "services", "", True, None),
    ("4203", "Clases grupales", "income", "services", "", True, None),
    ("4301", "Venta de suplementos", "income", "sales", "", True, None),
    ("4302", "Venta de bebidas", "income", "sales", "", True, None),
    ("4303", "Venta de accesorios", "income", "sales", "", True, None),
    ("4801", "Otros ingresos", "income", "other_income", "", True, None),
    ("4951", "Descuentos y devoluciones", "income", "discounts", "", False, "discounts"),
    ("4961", "Utilidad en venta de activos", "income", "other_income", "", False, "asset_gain"),
    # Costos
    ("5101", "Costo de mercancía vendida", "expense", "cogs", "variable", True, None),
    # Gastos fijos
    ("6101", "Renta", "expense", "rent", "fixed", True, None),
    ("6102", "Nómina", "expense", "payroll", "fixed", True, None),
    ("6103", "Internet", "expense", "utilities", "fixed", True, None),
    ("6104", "Licencias de software", "expense", "admin", "fixed", True, None),
    ("6105", "Seguridad", "expense", "utilities", "fixed", True, None),
    ("6106", "Seguros", "expense", "admin", "fixed", True, None),
    ("6107", "Servicios administrativos", "expense", "admin", "fixed", True, None),
    # Gastos variables
    ("6201", "Electricidad", "expense", "utilities", "variable", True, None),
    ("6202", "Agua", "expense", "utilities", "variable", True, None),
    ("6203", "Material de limpieza", "expense", "maintenance", "variable", True, None),
    ("6204", "Mantenimiento", "expense", "maintenance", "variable", True, None),
    ("6205", "Publicidad", "expense", "advertising", "variable", True, None),
    ("6206", "Comisiones", "expense", "other_opex", "variable", True, None),
    ("6207", "Insumos", "expense", "direct_costs", "variable", True, None),
    ("6299", "Otros gastos", "expense", "other_opex", "variable", True, None),
    # Gastos del sistema
    ("6301", "Depreciación", "expense", "depreciation", "fixed", False, "depreciation"),
    ("6401", "Sobrantes y faltantes de caja", "expense", "other_opex", "variable", False, "cash_diff"),
    ("6402", "Pérdida en baja de activos", "expense", "other_opex", "", False, "asset_loss"),
    # Resultado financiero e impuestos
    ("7101", "Intereses ganados", "income", "interest_income", "", True, None),
    ("7102", "Otros ingresos financieros", "income", "other_financial", "", True, None),
    ("7201", "Intereses pagados", "expense", "interest_expense", "fixed", True, None),
    ("7202", "Comisiones y otros gastos financieros", "expense", "other_financial", "variable", True, None),
    ("8101", "Impuestos sobre la utilidad", "expense", "taxes", "", True, None),
]


def seed(apps, schema_editor):
    LedgerAccount = apps.get_model("finance", "LedgerAccount")
    MoneyAccount = apps.get_model("finance", "MoneyAccount")
    FinanceSettings = apps.get_model("finance", "FinanceSettings")
    for code, name, type_, line, cls, is_cat, key in ACCOUNTS:
        LedgerAccount.objects.get_or_create(
            code=code,
            defaults=dict(name=name, type=type_, line=line, classification=cls, is_category=is_cat, system_key=key),
        )
    cash_l, _ = LedgerAccount.objects.get_or_create(code="1101", defaults=dict(name="Caja de efectivo", type="asset", line="cash"))
    bank_l, _ = LedgerAccount.objects.get_or_create(code="1102", defaults=dict(name="Cuenta bancaria", type="asset", line="cash"))
    cash, _ = MoneyAccount.objects.get_or_create(ledger=cash_l, defaults=dict(name="Caja de efectivo", kind="cash"))
    bank, _ = MoneyAccount.objects.get_or_create(ledger=bank_l, defaults=dict(name="Cuenta bancaria", kind="bank"))
    FinanceSettings.objects.get_or_create(
        pk=1, defaults=dict(cash_account=cash, transfer_account=bank, card_account=bank, other_account=cash)
    )


class Migration(migrations.Migration):
    dependencies = [("finance", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
