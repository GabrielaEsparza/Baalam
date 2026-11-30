import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertTriangle, Info, Table2 } from "lucide-react";
import { Card, ErrorBox, Spinner, cx } from "@/components/ui";
import { fin } from "./api";
import { Header, Kpi, Legend, PeriodFilter, SERIES, chartAxis, mxn, mxnShort, pctTxt, tooltipStyle, usePeriod } from "./ui";

interface Dash {
  kpis: Record<string, string | number | boolean | null>;
  series: { month: string; label: string; income: string; expenses: string; gross: string; operating: string; net: string; cash_net: string; cash_balance: string }[];
  income_by_category: { name: string; amount: string }[];
  expense_by_category: { name: string; amount: string; classification: string }[];
  budget_vs_actual: { name: string; type: string; budgeted: string; actual: string }[];
  alerts: { level: string; text: string; amount?: string; to: string }[];
  prev_start: string;
  prev_end: string;
}

const short = (key: string) => {
  const [y, m] = key.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("es-MX", { month: "short" }).replace(".", "") + (m === 1 ? ` ${String(y).slice(2)}` : "");
};
const n = (v: unknown) => Number(v ?? 0);
const ALERT_LINK: Record<string, string> = { cobrar: "cobrar", pagar: "pagar", presupuestos: "presupuestos", caja: "caja", periodos: "ajustes" };

export default function FinanceDashboard() {
  const [p] = usePeriod();
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["finance", "dashboard", p.start, p.end],
    queryFn: () => fin<Dash>("/dashboard", { query: { start: p.start, end: p.end } }),
  });
  return (
    <div>
      <Header title="Resumen financiero" sub="Todo se calcula con los movimientos registrados (devengado y flujo real)." />
      <PeriodFilter />
      {isLoading ? <Spinner /> : error ? <ErrorBox error={error} onRetry={refetch} /> : data && <Body d={data} />}
    </div>
  );
}

function Body({ d }: { d: Dash }) {
  const k = d.kpis;
  const series = d.series.map((r) => ({ ...r, l: short(r.month), income: n(r.income), expenses: n(r.expenses), net: n(r.net), operating: n(r.operating), cash_net: n(r.cash_net), cash_balance: n(r.cash_balance) }));
  return (
    <div className="space-y-5">
      {d.alerts.length > 0 && (
        <Card className="space-y-2 p-3">
          {d.alerts.map((a, i) => (
            <Link key={i} to={`/coach/finanzas/${ALERT_LINK[a.to] ?? ""}`} className="flex items-center gap-2 rounded-btn px-1 py-1 text-sm hover:bg-surface-2">
              {a.level === "info" ? <Info className="size-4 shrink-0 text-ink-2" /> : <AlertTriangle className={cx("size-4 shrink-0", a.level === "danger" ? "text-danger" : "text-warning")} />}
              <span className="flex-1">{a.text}</span>
              {a.amount && <b className="tabular-nums">{mxn(a.amount)}</b>}
            </Link>
          ))}
        </Card>
      )}

      <div className="grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-4">
        <Kpi label="Ingresos" value={mxn(k.income as string)} delta={k.income_var as number | null} sub="vs periodo anterior" />
        <Kpi label="Egresos" value={mxn(k.expenses as string)} delta={k.expenses_var as number | null} goodWhenUp={false} sub="vs periodo anterior" />
        <Kpi label="Utilidad bruta" value={mxn(k.gross as string)} sub={`Antes: ${mxn(k.gross_prev as string)}`} />
        <Kpi label="Utilidad operativa" value={mxn(k.operating as string)} sub={`Antes: ${mxn(k.operating_prev as string)}`} />
        <Kpi
          label="Utilidad neta"
          value={mxn(k.net as string)}
          delta={k.net_var as number | null}
          sub={k.net_complete ? "completa" : "preliminar"}
          hint="Preliminar mientras falten impuestos, depreciación o el periodo no termine."
        />
        <Kpi label="Margen de rentabilidad" value={pctTxt(k.margin as number | null)} sub={`Antes: ${pctTxt(k.margin_prev as number | null)}`} />
        <Kpi label="Flujo de efectivo" value={mxn(k.cash_flow as string)} sub={`Antes: ${mxn(k.cash_flow_prev as string)}`} />
        <Kpi label="Caja y bancos (hoy)" value={mxn(k.cash as string)} sub={`Al cierre del periodo: ${mxn(k.cash_at_end as string)}`} />
        <Kpi label="Cuentas por cobrar" value={mxn(k.receivables as string)} />
        <Kpi label="Cuentas por pagar" value={mxn(k.payables as string)} />
        <Kpi
          label="Punto de equilibrio"
          value={k.breakeven_reachable ? `${k.breakeven_members ?? 0} miembros` : "No alcanzable"}
          sub={`Hoy: ${k.active_members} activos`}
        />
        <Kpi label="Miembros activos" value={String(k.active_members)} />
        <Kpi label="Ingreso promedio por miembro" value={k.arpm ? mxn(k.arpm as string) : "—"} sub="mensualidades / mes" />
        <Kpi
          label="Presupuesto utilizado"
          value={pctTxt(k.budget_used_pct as number | null)}
          sub={Number(k.budget_expense) ? `de ${mxn(k.budget_expense as string)} en gastos` : "sin presupuesto"}
        />
      </div>

      <div className="grid gap-3 lg:grid-cols-2">
        <ChartCard
          title="Ingresos contra gastos por mes"
          legend={[{ label: "Ingresos", color: SERIES.income }, { label: "Gastos", color: SERIES.expense }]}
          table={<SimpleTable head={["Mes", "Ingresos", "Gastos"]} rows={series.map((r) => [r.label, mxn(r.income), mxn(r.expenses)])} />}
        >
          <BarChart data={series} margin={{ top: 8, right: 4, left: 0, bottom: 0 }} barGap={2} barCategoryGap="24%">
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="l" {...chartAxis} />
            <YAxis width={52} tickFormatter={mxnShort} {...chartAxis} />
            <Tooltip cursor={{ fill: "var(--surface-2)" }} contentStyle={tooltipStyle} formatter={(v) => mxn(Number(v))} labelFormatter={(_, pl) => (pl?.[0]?.payload as { label: string })?.label ?? ""} />
            <Bar dataKey="income" name="Ingresos" fill={SERIES.income} radius={[4, 4, 0, 0]} maxBarSize={22} />
            <Bar dataKey="expenses" name="Gastos" fill={SERIES.expense} radius={[4, 4, 0, 0]} maxBarSize={22} />
          </BarChart>
        </ChartCard>

        <ChartCard
          title="Evolución de la utilidad"
          legend={[{ label: "Utilidad neta", color: SERIES.profit }, { label: "Utilidad operativa", color: SERIES.income, dashed: true }]}
          table={<SimpleTable head={["Mes", "Operativa", "Neta"]} rows={series.map((r) => [r.label, mxn(r.operating), mxn(r.net)])} />}
        >
          <LineChart data={series} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="l" {...chartAxis} />
            <YAxis width={52} tickFormatter={mxnShort} {...chartAxis} />
            <ReferenceLine y={0} stroke="var(--text-2)" />
            <Tooltip contentStyle={tooltipStyle} formatter={(v) => mxn(Number(v))} labelFormatter={(_, pl) => (pl?.[0]?.payload as { label: string })?.label ?? ""} />
            <Line type="monotone" dataKey="net" name="Utilidad neta" stroke={SERIES.profit} strokeWidth={2} dot={{ r: 3 }} />
            <Line type="monotone" dataKey="operating" name="Utilidad operativa" stroke={SERIES.income} strokeWidth={2} strokeDasharray="5 4" dot={false} />
          </LineChart>
        </ChartCard>

        <CategoryBars title="Gastos por categoría" rows={d.expense_by_category} color={SERIES.expense} empty="Sin gastos en el periodo." />
        <CategoryBars title="Ingresos por concepto" rows={d.income_by_category} color={SERIES.income} empty="Sin ingresos en el periodo." />

        <ChartCard
          title="Flujo de efectivo histórico"
          legend={[{ label: "Flujo neto del mes", color: SERIES.profit }]}
          table={<SimpleTable head={["Mes", "Flujo neto", "Saldo al cierre"]} rows={series.map((r) => [r.label, mxn(r.cash_net), mxn(r.cash_balance)])} />}
        >
          <BarChart data={series} margin={{ top: 8, right: 4, left: 0, bottom: 0 }} barCategoryGap="28%">
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis dataKey="l" {...chartAxis} />
            <YAxis width={52} tickFormatter={mxnShort} {...chartAxis} />
            <ReferenceLine y={0} stroke="var(--text-2)" />
            <Tooltip cursor={{ fill: "var(--surface-2)" }} contentStyle={tooltipStyle} formatter={(v) => mxn(Number(v))} labelFormatter={(_, pl) => (pl?.[0]?.payload as { label: string })?.label ?? ""} />
            <Bar dataKey="cash_net" name="Flujo neto" fill={SERIES.profit} radius={[4, 4, 4, 4]} maxBarSize={26} />
          </BarChart>
        </ChartCard>

        <BudgetChart rows={d.budget_vs_actual.filter((r) => r.type === "expense")} />
      </div>
    </div>
  );
}

function ChartCard({ title, legend, table, children }: { title: string; legend: { label: string; color: string; dashed?: boolean }[]; table: ReactNode; children: React.ReactElement }) {
  const [showTable, setShowTable] = useState(false);
  return (
    <Card>
      <div className="mb-2 flex items-start justify-between gap-2">
        <div className="space-y-1.5">
          <p className="font-semibold">{title}</p>
          {legend.length > 1 && <Legend items={legend} />}
        </div>
        <button onClick={() => setShowTable((t) => !t)} aria-pressed={showTable} className="flex h-8 shrink-0 items-center gap-1 rounded-full px-2.5 text-xs font-semibold text-orchid hover:bg-surface-2">
          <Table2 className="size-4" /> {showTable ? "Gráfica" : "Datos"}
        </button>
      </div>
      {showTable ? (
        <div className="max-h-64 overflow-y-auto">{table}</div>
      ) : (
        <div className="-ml-2 h-56" role="img" aria-label={title}>
          <ResponsiveContainer>{children}</ResponsiveContainer>
        </div>
      )}
    </Card>
  );
}

function SimpleTable({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <table className="w-full text-sm tabular-nums">
      <thead>
        <tr>{head.map((h, i) => <th key={h} className={cx("py-1.5 text-xs font-semibold uppercase text-ink-2", i ? "text-right" : "text-left")}>{h}</th>)}</tr>
      </thead>
      <tbody className="divide-y divide-line">
        {rows.map((r, i) => (
          <tr key={i}>{r.map((c, j) => <td key={j} className={cx("py-1.5 capitalize", j > 0 && "text-right")}>{c}</td>)}</tr>
        ))}
      </tbody>
    </table>
  );
}

/** Distribución por categoría como barras horizontales de un solo color (más legible que un pastel). */
function CategoryBars({ title, rows, color, empty }: { title: string; rows: { name: string; amount: string }[]; color: string; empty: string }) {
  const total = rows.reduce((a, r) => a + n(r.amount), 0);
  const top = rows.slice(0, 8);
  const rest = rows.slice(8).reduce((a, r) => a + n(r.amount), 0);
  const items = rest > 0 ? [...top, { name: "Otras", amount: String(rest) }] : top;
  return (
    <Card>
      <p className="mb-3 font-semibold">{title}</p>
      {items.length === 0 ? (
        <p className="py-8 text-center text-sm text-ink-2">{empty}</p>
      ) : (
        <ul className="space-y-2.5">
          {items.map((r) => {
            const share = total ? (n(r.amount) / total) * 100 : 0;
            return (
              <li key={r.name} title={`${r.name}: ${mxn(r.amount)} (${share.toFixed(1)}%)`}>
                <div className="mb-1 flex justify-between gap-2 text-sm">
                  <span className="truncate">{r.name}</span>
                  <span className="shrink-0 tabular-nums text-ink-2">
                    <b className="text-ink">{mxn(r.amount)}</b> · {share.toFixed(0)}%
                  </span>
                </div>
                <div className="h-2 rounded-full bg-surface-2">
                  <div className="h-2 rounded-full" style={{ width: `${Math.max(2, share)}%`, background: color }} />
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

function BudgetChart({ rows }: { rows: { name: string; budgeted: string; actual: string }[] }) {
  return (
    <Card>
      <div className="mb-3 space-y-1.5">
        <p className="font-semibold">Presupuesto contra gastos reales</p>
        <Legend items={[{ label: "Presupuesto", color: SERIES.muted }, { label: "Real", color: SERIES.expense }]} />
      </div>
      {rows.length === 0 ? (
        <p className="py-8 text-center text-sm text-ink-2">
          No hay presupuesto de gastos para este periodo. <Link to="/coach/finanzas/presupuestos" className="font-semibold text-orchid underline">Crear uno</Link>
        </p>
      ) : (
        <ul className="space-y-3">
          {rows.map((r) => {
            const max = Math.max(n(r.budgeted), n(r.actual), 1);
            const over = n(r.actual) > n(r.budgeted);
            return (
              <li key={r.name} title={`${r.name}: real ${mxn(r.actual)} de ${mxn(r.budgeted)}`}>
                <div className="mb-1 flex justify-between gap-2 text-sm">
                  <span className="truncate">{r.name}</span>
                  <span className={cx("shrink-0 tabular-nums", over ? "font-semibold text-danger" : "text-ink-2")}>
                    {mxn(r.actual)} / {mxn(r.budgeted)}
                  </span>
                </div>
                <div className="space-y-0.5">
                  <div className="h-1.5 rounded-full" style={{ width: `${(n(r.budgeted) / max) * 100}%`, background: SERIES.muted }} />
                  <div className="h-1.5 rounded-full" style={{ width: `${Math.max(1, (n(r.actual) / max) * 100)}%`, background: SERIES.expense }} />
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
