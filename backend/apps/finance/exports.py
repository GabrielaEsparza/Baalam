"""Exportación de reportes a PDF (reportlab) y Excel (openpyxl).

Cada reporte se describe como un `Doc` (título, periodo, tablas) y se dibuja igual en ambos
formatos: logotipo de Báalam, periodo consultado, fecha de generación, totales y formato MXN.
"""
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from django.utils import timezone

from apps.accounts.services import ServiceError

from . import reports as rp
from . import services as sv
from .ledger import month_name
from .models import Budget, Expense, Income

LOGO = Path(__file__).parent / "assets" / "logo.png"
DISCLAIMER = "Reporte de administración financiera interna. No sustituye la contabilidad fiscal ni está certificado."
STATUS = {
    "pending": "Pendiente", "partial": "Parcial", "paid": "Pagada", "overdue": "Vencida", "cancelled": "Cancelada",
    "active": "Vigente", "meta_cumplida": "Meta cumplida", "en_camino": "En camino", "por_debajo": "Por debajo",
    "excedido": "Excedido", "al_limite": "Al límite", "dentro": "Dentro", "sin_presupuesto": "Sin presupuesto",
}
METHODS = {"cash": "Efectivo", "transfer": "Transferencia", "card": "Tarjeta", "other": "Otro", "": "—"}


@dataclass
class Table:
    title: str
    columns: list[tuple[str, str]]  # (encabezado, tipo: text|money|pct|int|date)
    rows: list[tuple[list, str]] = field(default_factory=list)  # (celdas, estilo: ""|header|subtotal|total)


@dataclass
class Doc:
    title: str
    period: str
    tables: list[Table]
    notes: list[str] = field(default_factory=list)


def fmt_period(start: date, end: date) -> str:
    from .ledger import month_end

    if start.day == 1 and end == month_end(start):
        return month_name(start).capitalize()
    return f"{start.strftime('%d/%m/%Y')} al {end.strftime('%d/%m/%Y')}"


def money(v) -> str:
    if v is None or v == "":
        return "—"
    d = Decimal(str(v))
    sign = "-" if d < 0 else ""
    return f"{sign}${abs(d):,.2f}"


def cell_text(v, kind: str) -> str:
    if v is None or v == "":
        return "—" if kind != "text" else ""
    if kind == "money":
        return money(v)
    if kind == "pct":
        return f"{float(v):.1f}%"
    if kind == "date":
        return v.strftime("%d/%m/%Y") if isinstance(v, (date, datetime)) else str(v)
    return str(v)


# ---------------- Constructores por reporte ----------------


def doc_income_statement(start, end, compare="previous") -> Doc:
    r = rp.income_statement(start, end, compare)
    t = Table("Estado de resultados", [("Concepto", "text"), ("Actual", "money"), ("Anterior", "money"), ("Variación", "pct")])
    for row in r["rows"]:
        if row["kind"] == "header":
            t.rows.append(([row["label"], None, None, None], "header"))
        else:
            style = {"line": "", "subtotal": "subtotal", "total": "total"}[row["kind"]]
            t.rows.append(([("   " if style == "" else "") + row["label"], row["amount"], row["prev"], row["var_pct"]], style))
    m = r["metrics"]
    ratios = Table("Indicadores", [("Indicador", "text"), ("Actual", "text"), ("Anterior", "text")])
    pctxt = lambda v: "—" if v is None else f"{v:.1f}%"  # noqa: E731
    ratios.rows += [
        (["Margen bruto", pctxt(m["gross_margin"]), pctxt(m["prev_gross_margin"])], ""),
        (["Margen operativo", pctxt(m["operating_margin"]), pctxt(m["prev_operating_margin"])], ""),
        (["Margen neto", pctxt(m["net_margin"]), pctxt(m["prev_net_margin"])], ""),
        (["EBITDA", money(m["ebitda"]) if m["ebitda_available"] else "Información incompleta", money(m["prev_ebitda"])], ""),
    ]
    notes = [f"Comparado contra: {fmt_period(r['prev_start'], r['prev_end'])}"]
    if r["preliminary"]:
        notes.append("PRELIMINAR: " + " ".join(r["warnings"]))
    return Doc("Estado de resultados", fmt_period(start, end), [t, ratios], notes)


def doc_cash_flow(start, end) -> Doc:
    r = rp.cash_flow(start, end)
    t = Table("Estado de flujo de efectivo (método directo)", [("Concepto", "text"), ("Importe", "money")])
    t.rows.append((["Saldo inicial de efectivo", r["opening"]], "subtotal"))
    for sec in r["sections"]:
        t.rows.append(([sec["label"], None], "header"))
        for ln in sec["lines"]:
            t.rows.append((["   " + ln["label"], ln["amount"]], ""))
        t.rows.append(([f"Flujo neto de {sec['label'].lower()}", sec["total"]], "subtotal"))
    t.rows += [
        (["Total de entradas", r["inflows"]], ""),
        (["Total de salidas", "-" + r["outflows"] if Decimal(r["outflows"]) else r["outflows"]], ""),
        (["Flujo neto de efectivo", r["net"]], "total"),
        (["Saldo final de efectivo", r["closing"]], "total"),
    ]
    acc = Table("Saldos por cuenta", [("Cuenta", "text"), ("Saldo inicial", "money"), ("Entradas", "money"),
                                     ("Salidas", "money"), ("Saldo final", "money")])
    for a in r["accounts"]:
        acc.rows.append(([a["name"], a["opening"], a["inflows"], a["outflows"], a["closing"]], ""))
    return Doc("Estado de flujo de efectivo", fmt_period(start, end), [t, acc],
               ["Las transferencias entre cuentas propias no se cuentan como entradas ni salidas."])


def doc_budget(budget_id: int) -> Doc:
    b = Budget.objects.filter(id=budget_id).first()
    if not b:
        raise ServiceError("Ese presupuesto no existe.", "not_found", 404)
    r = rp.budget_comparison(b)
    t = Table("Presupuesto contra real", [("Categoría", "text"), ("Tipo", "text"), ("Presupuesto", "money"), ("Real", "money"),
                                          ("Diferencia", "money"), ("Variación", "pct"), ("% utilizado", "pct"), ("Estado", "text")])
    for row in r["rows"]:
        t.rows.append(([row["category"], "Ingreso" if row["type"] == "income" else "Egreso", row["budgeted"], row["actual"],
                        row["diff"], row["var_pct"], row["used_pct"], STATUS.get(row["status"], row["status"])], ""))
    for k, lab in (("income", "Total ingresos"), ("expense", "Total egresos")):
        tt = r["totals"][k]
        t.rows.append(([lab, "", tt["budgeted"], tt["actual"], tt["diff"], None, tt["used_pct"], ""], "subtotal"))
    t.rows.append((["Resultado", "", r["result"]["budgeted"], r["result"]["actual"], None, None, None, ""], "total"))
    return Doc(f"Presupuesto · {Budget.Scenario(b.scenario).label}", r["label"], [t], [r["notes"]] if r["notes"] else [])


def _aging(r) -> Table:
    t = Table("Antigüedad de saldos", [("Rango", "text"), ("Saldo", "money")])
    for a in r["aging"]:
        t.rows.append(([a["label"], a["amount"]], ""))
    t.rows.append((["Total", r["total"]], "total"))
    return t


def doc_receivables(status="open") -> Doc:
    r = rp.receivables(status)
    t = Table("Cuentas por cobrar", [("Cliente", "text"), ("Concepto", "text"), ("Original", "money"), ("Pagado", "money"),
                                     ("Saldo", "money"), ("Emisión", "date"), ("Vencimiento", "date"), ("Días atraso", "int"),
                                     ("Estado", "text")])
    for x in r["rows"]:
        t.rows.append(([x["customer_name"], x["concept"], x["original_amount"], x["paid_amount"], x["balance"],
                        x["issued_on"], x["due_on"], x["days_overdue"], STATUS.get(x["status"], x["status"])], ""))
    t.rows.append((["Total", "", sum((Decimal(x["original_amount"]) for x in r["rows"]), Decimal(0)),
                    sum((Decimal(x["paid_amount"]) for x in r["rows"]), Decimal(0)),
                    sum((Decimal(x["balance"]) for x in r["rows"]), Decimal(0)), None, None, None, ""], "total"))
    return Doc("Cuentas por cobrar", f"Al {sv.today().strftime('%d/%m/%Y')}", [t, _aging(r)])


def doc_payables(status="open") -> Doc:
    r = rp.payables(status)
    t = Table("Cuentas por pagar", [("Proveedor", "text"), ("Concepto", "text"), ("Categoría", "text"), ("Original", "money"),
                                    ("Pagado", "money"), ("Saldo", "money"), ("Vencimiento", "date"), ("Días atraso", "int"),
                                    ("Estado", "text")])
    for x in r["rows"]:
        t.rows.append(([x["supplier"], x["concept"], x["category"], x["original_amount"], x["paid_amount"], x["balance"],
                        x["due_on"], x["days_overdue"], STATUS.get(x["status"], x["status"])], ""))
    t.rows.append((["Total", "", "", sum((Decimal(x["original_amount"]) for x in r["rows"]), Decimal(0)),
                    sum((Decimal(x["paid_amount"]) for x in r["rows"]), Decimal(0)),
                    sum((Decimal(x["balance"]) for x in r["rows"]), Decimal(0)), None, None, ""], "total"))
    return Doc("Cuentas por pagar", f"Al {sv.today().strftime('%d/%m/%Y')}", [t, _aging(r)])


def doc_incomes(start, end) -> Doc:
    qs = Income.objects.filter(recognized_on__gte=start, recognized_on__lte=end).select_related("category", "money_account")
    t = Table("Historial de ingresos", [("Fecha", "date"), ("Concepto", "text"), ("Categoría", "text"), ("Cliente", "text"),
                                        ("Método", "text"), ("Cuenta", "text"), ("Cobrado", "date"), ("Estado", "text"),
                                        ("Importe", "money")])
    total = Decimal(0)
    for i in qs.order_by("recognized_on", "id"):
        t.rows.append(([i.recognized_on, i.concept, i.category.name, i.customer_name, METHODS.get(i.method, i.method),
                        i.money_account.name if i.money_account else "", i.collected_on,
                        STATUS.get(i.status, i.status), i.amount], ""))
        if i.status == "active":
            total += i.amount
    t.rows.append((["Total vigente", "", "", "", "", "", None, "", total], "total"))
    return Doc("Historial de ingresos", fmt_period(start, end), [t],
               ["Fecha = inicio del devengo. Los cancelados se muestran pero no suman."])


def doc_expenses(start, end) -> Doc:
    qs = Expense.objects.filter(recognized_on__gte=start, recognized_on__lte=end).select_related("category", "money_account")
    t = Table("Historial de egresos", [("Fecha", "date"), ("Concepto", "text"), ("Categoría", "text"), ("Clasificación", "text"),
                                       ("Proveedor", "text"), ("Pagado", "date"), ("Estado", "text"), ("Importe", "money")])
    total = Decimal(0)
    for e in qs.order_by("recognized_on", "id"):
        state = "Cancelado" if e.status == "cancelled" else ("Pagado" if e.paid_on else "Por pagar")
        t.rows.append(([e.recognized_on, e.concept, e.category.name, e.category.get_classification_display(),
                        e.supplier, e.paid_on, state, e.amount], ""))
        if e.status == "active":
            total += e.amount
    t.rows.append((["Total vigente", "", "", "", "", None, "", total], "total"))
    return Doc("Historial de egresos", fmt_period(start, end), [t], ["Los cancelados se muestran pero no suman."])


def doc_breakeven(fixed, price, variable, members, target) -> Doc:
    r = rp.breakeven(fixed, price, variable, int(members), target)
    t = Table("Supuestos", [("Variable", "text"), ("Valor", "text")])
    t.rows += [
        (["Costos fijos mensuales", money(r["fixed_costs"])], ""),
        (["Precio promedio neto de mensualidad", money(r["price"])], ""),
        (["Costo variable por miembro", money(r["variable_cost"])], ""),
        (["Margen de contribución por miembro", money(r["contribution"])], ""),
        (["Miembros activos", str(r["members"])], ""),
        (["Utilidad mensual objetivo", money(r["target_profit"])], ""),
    ]
    res = Table("Resultados", [("Indicador", "text"), ("Valor", "text")])
    if not r["reachable"]:
        res.rows.append((["Punto de equilibrio", "No alcanzable: el margen de contribución es 0 o negativo"], "total"))
    else:
        gap = r["gap"]
        res.rows += [
            (["Miembros para el punto de equilibrio", str(r["members_needed"])], "total"),
            (["Miembros " + ("excedentes" if gap >= 0 else "faltantes"), str(abs(gap))], ""),
            (["Ingresos necesarios para cubrir costos", money(r["revenue_needed"])], ""),
            (["Margen de seguridad", "—" if r["safety_margin_pct"] is None else f"{r['safety_margin_pct']:.1f}%"], ""),
            (["Utilidad estimada", money(r["estimated_profit"])], ""),
            (["Miembros para la utilidad objetivo", str(r["members_for_target"])], ""),
        ]
    return Doc("Punto de equilibrio", f"Simulación al {sv.today().strftime('%d/%m/%Y')}", [t, res],
               ["Simulación: no modifica los registros financieros."])


# ---------------- Render ----------------


def render_xlsx(doc: Doc) -> bytes:
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = doc.title[:31]
    purple = "5B2A86"
    if LOGO.exists():
        img = XLImage(str(LOGO))
        img.width = img.height = 56
        ws.add_image(img, "A1")
    ws.row_dimensions[1].height = 22
    ws["B1"] = "BÁALAM GYM"
    ws["B1"].font = Font(bold=True, size=14, color=purple)
    ws["B2"] = doc.title
    ws["B2"].font = Font(bold=True, size=12)
    ws["B3"] = f"Periodo: {doc.period}"
    ws["B4"] = f"Generado: {timezone.localtime().strftime('%d/%m/%Y %H:%M')}"
    row = 6
    widths: dict[int, int] = {}
    fmt = {"money": '"$"#,##0.00;[Red]-"$"#,##0.00', "pct": '0.0"%"', "int": "0", "date": "dd/mm/yyyy"}
    for t in doc.tables:
        ws.cell(row=row, column=1, value=t.title).font = Font(bold=True, size=12, color=purple)
        row += 1
        for c, (label, _) in enumerate(t.columns, start=1):
            cell = ws.cell(row=row, column=c, value=label)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=purple)
            cell.alignment = Alignment(horizontal="center")
            widths[c] = max(widths.get(c, 10), len(label) + 2)
        row += 1
        for cells, style in t.rows:
            for c, ((_, kind), v) in enumerate(zip(t.columns, cells), start=1):
                if v is None or v == "":
                    val = None
                elif kind == "money":
                    val = float(Decimal(str(v)))
                elif kind in ("pct", "int"):
                    val = float(v) if kind == "pct" else int(v)
                elif kind == "date":
                    val = v
                else:
                    val = str(v)
                cell = ws.cell(row=row, column=c, value=val)
                if kind in fmt and val is not None:
                    cell.number_format = fmt[kind]
                if style in ("header", "subtotal", "total"):
                    cell.font = Font(bold=True)
                if style == "total":
                    cell.fill = PatternFill("solid", fgColor="F3EEF5")
                widths[c] = max(widths.get(c, 10), min(48, len(cell_text(v, kind)) + 2))
            row += 1
        row += 1
    for n in doc.notes + [DISCLAIMER]:
        ws.cell(row=row, column=1, value=n).font = Font(italic=True, color="6B6375")
        row += 1
    from openpyxl.utils import get_column_letter

    for c, w in widths.items():
        ws.column_dimensions[get_column_letter(c)].width = w
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def render_pdf(doc: Doc) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table as RLTable, TableStyle

    wide = any(len(t.columns) > 5 for t in doc.tables)
    size = landscape(letter) if wide else letter
    buf = BytesIO()
    pdf = SimpleDocTemplate(buf, pagesize=size, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm,
                            bottomMargin=14 * mm, title=doc.title, author="BÁALAM GYM")
    st = getSampleStyleSheet()
    purple = colors.HexColor("#5B2A86")
    h = ParagraphStyle("h", parent=st["Title"], fontSize=16, textColor=purple, alignment=0, spaceAfter=2)
    small = ParagraphStyle("s", parent=st["Normal"], fontSize=8.5, textColor=colors.HexColor("#6B6375"))
    cell = ParagraphStyle("c", parent=st["Normal"], fontSize=8.5, leading=10.5)
    sec = ParagraphStyle("sec", parent=st["Heading3"], textColor=purple, spaceBefore=8, spaceAfter=4)
    story = []
    head = [Paragraph(f"BÁALAM GYM · {doc.title}", h),
            Paragraph(f"Periodo: {doc.period} &nbsp;·&nbsp; Generado: {timezone.localtime().strftime('%d/%m/%Y %H:%M')}", small)]
    if LOGO.exists():
        top = RLTable([[Image(str(LOGO), width=16 * mm, height=16 * mm), head]], colWidths=[20 * mm, None])
        top.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        story.append(top)
    else:
        story += head
    story.append(Spacer(1, 6))
    avail = size[0] - 28 * mm
    for t in doc.tables:
        story.append(Paragraph(t.title, sec))
        data = [[Paragraph(f"<b>{lab}</b>", cell) for lab, _ in t.columns]]
        styles = [
            ("BACKGROUND", (0, 0), (-1, 0), purple),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#E9DFEE")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ]
        for i, (cells, style) in enumerate(t.rows, start=1):
            row = []
            for (_, kind), v in zip(t.columns, cells):
                txt = cell_text(v, kind).replace("&", "&amp;").replace("<", "&lt;")
                if style in ("header", "subtotal", "total"):
                    txt = f"<b>{txt}</b>"
                row.append(Paragraph(txt, ParagraphStyle("r", parent=cell, alignment=2 if kind in ("money", "pct", "int") else 0)))
            data.append(row)
            if style == "total":
                styles.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F3EEF5")))
            elif style == "header":
                styles.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#FAF8FB")))
        first = avail * (0.34 if len(t.columns) <= 4 else 0.2)
        rest = (avail - first) / max(1, len(t.columns) - 1)
        tbl = RLTable(data, colWidths=[first] + [rest] * (len(t.columns) - 1), repeatRows=1)
        tbl.setStyle(TableStyle(styles))
        story.append(tbl)
    story.append(Spacer(1, 8))
    for n in doc.notes + [DISCLAIMER]:
        story.append(Paragraph(n.replace("&", "&amp;"), small))
    pdf.build(story)
    return buf.getvalue()


def build(report: str, params: dict) -> Doc:
    start, end = params.get("start"), params.get("end")
    builders = {
        "income_statement": lambda: doc_income_statement(start, end, params.get("compare") or "previous"),
        "cash_flow": lambda: doc_cash_flow(start, end),
        "budget": lambda: doc_budget(int(params.get("budget_id") or 0)),
        "receivables": lambda: doc_receivables(params.get("status") or "open"),
        "payables": lambda: doc_payables(params.get("status") or "open"),
        "incomes": lambda: doc_incomes(start, end),
        "expenses": lambda: doc_expenses(start, end),
        "breakeven": lambda: doc_breakeven(params.get("fixed") or 0, params.get("price") or 0,
                                           params.get("variable") or 0, params.get("members") or 0,
                                           params.get("target") or 0),
    }
    if report not in builders:
        raise ServiceError("Reporte desconocido.", "not_found", 404)
    if report in ("income_statement", "cash_flow", "incomes", "expenses") and not (start and end):
        raise ServiceError("Indica el periodo.")
    return builders[report]()
