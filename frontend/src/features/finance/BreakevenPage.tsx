import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { RotateCcw } from "lucide-react";
import { Button, Card, ErrorBox, Field, Input, Spinner, cx } from "@/components/ui";
import { fin } from "./api";
import { ExportButtons, Header, Legend, MoneyInput, Notice, SERIES, chartAxis, mxn, mxnShort, pctTxt, tooltipStyle } from "./ui";

interface Defaults {
  fixed_costs: string;
  price: string;
  variable_cost: string;
  members: number;
  basis: { months_with_data: number; variable_from_settings: boolean };
}

const cents = (s: string) => Math.round(Number(s || 0) * 100);

/** Mismas fórmulas que el backend, en centavos enteros (sin errores de punto flotante). */
export function calcBreakeven(fixed: string, price: string, variable: string, members: number, target: string) {
  const F = cents(fixed), P = cents(price), V = cents(variable), T = cents(target);
  const contribution = P - V;
  const estimated = (members * contribution - F) / 100;
  if (contribution <= 0) return { reachable: false as const, contribution: contribution / 100, estimated };
  const needed = F > 0 ? Math.ceil(F / contribution) : 0;
  const forTarget = Math.ceil((F + T) / contribution);
  return {
    reachable: true as const,
    contribution: contribution / 100,
    needed,
    gap: members - needed,
    revenueNeeded: (needed * P) / 100,
    safety: members ? ((members - needed) / members) * 100 : null,
    forTarget,
    estimated,
  };
}

export default function BreakevenPage() {
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["finance", "breakeven"], queryFn: () => fin<{ defaults: Defaults }>("/breakeven") });
  const [v, setV] = useState({ fixed: "", price: "", variable: "", members: "0", target: "" });
  const reset = () => data && setV({ fixed: data.defaults.fixed_costs, price: data.defaults.price, variable: data.defaults.variable_cost, members: String(data.defaults.members), target: "" });
  useEffect(reset, [data]); // eslint-disable-line react-hooks/exhaustive-deps
  const members = Number(v.members || 0);
  const r = calcBreakeven(v.fixed, v.price, v.variable, members, v.target);
  const chart = useMemo(() => {
    if (!r.reachable) return [];
    const top = Math.round(Math.max(r.needed, members, r.forTarget, 10) * 1.4) + 1;
    const step = Math.max(1, Math.floor(top / 40));
    const pts = [];
    for (let x = 0; x <= top; x += step) pts.push({ x, revenue: x * Number(v.price || 0), costs: Number(v.fixed || 0) + x * Number(v.variable || 0) });
    return pts;
  }, [r, members, v]);

  if (isLoading) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={refetch} />;
  return (
    <div>
      <Header
        title="Punto de equilibrio"
        sub="Simula escenarios: cambiar estos valores no modifica ningún registro financiero."
        right={
          <>
            <Button size="sm" variant="secondary" icon={RotateCcw} onClick={reset}>Valores reales</Button>
            <ExportButtons report="breakeven" params={{ fixed: v.fixed || 0, price: v.price || 0, variable: v.variable || 0, members, target: v.target || 0 }} />
          </>
        }
      />
      {data && data.defaults.basis.months_with_data === 0 && (
        <Notice>Aún no hay meses completos con movimientos: los costos sugeridos están en cero. Captúralos manualmente para simular.</Notice>
      )}
      <div className="grid gap-4 lg:grid-cols-[320px_1fr]">
        <Card className="space-y-3">
          <Field label="Costos fijos mensuales" hint="Sugerido: promedio de gastos fijos (incl. depreciación) de los últimos 3 meses.">
            <MoneyInput value={v.fixed} onChange={(x) => setV({ ...v, fixed: x })} />
          </Field>
          <Field label="Precio promedio neto de mensualidad" hint="Sugerido: último pago de cada miembro activo ÷ meses del plan.">
            <MoneyInput value={v.price} onChange={(x) => setV({ ...v, price: x })} />
          </Field>
          <Field label="Costo variable por miembro" hint={data?.defaults.basis.variable_from_settings ? "Configurado en Cierres y ajustes." : "Sugerido: gastos variables ÷ miembros activos."}>
            <MoneyInput value={v.variable} onChange={(x) => setV({ ...v, variable: x })} />
          </Field>
          <Field label="Miembros activos">
            <Input inputMode="numeric" value={v.members} onChange={(e) => setV({ ...v, members: e.target.value.replace(/\D/g, "").slice(0, 6) })} />
          </Field>
          <Field label="Utilidad mensual objetivo (opcional)">
            <MoneyInput value={v.target} onChange={(x) => setV({ ...v, target: x })} />
          </Field>
        </Card>
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-3">
            <Stat label="Margen de contribución / miembro" value={mxn(r.contribution)} tone={r.contribution <= 0 ? "bad" : undefined} />
            {r.reachable ? (
              <>
                <Stat label="Miembros para el equilibrio" value={String(r.needed)} big />
                <Stat label="Miembros actuales" value={String(members)} />
                <Stat label={r.gap >= 0 ? "Miembros excedentes" : "Miembros faltantes"} value={String(Math.abs(r.gap))} tone={r.gap >= 0 ? "good" : "bad"} />
                <Stat label="Ingresos para cubrir costos" value={mxn(r.revenueNeeded)} />
                <Stat label="Margen de seguridad" value={pctTxt(r.safety === null ? null : Math.round(r.safety * 10) / 10)} tone={r.safety !== null && r.safety < 0 ? "bad" : undefined} />
                <Stat label="Utilidad estimada / mes" value={mxn(r.estimated)} tone={r.estimated < 0 ? "bad" : "good"} />
                <Stat label="Miembros para la utilidad objetivo" value={String(r.forTarget)} />
              </>
            ) : (
              <Card className="col-span-2 border-danger/40 p-3 text-sm md:col-span-2">
                <b className="text-danger">No existe un punto de equilibrio alcanzable</b> bajo estas condiciones: el costo variable por miembro es igual o mayor que el precio de la mensualidad.
              </Card>
            )}
          </div>
          {r.reachable && (
            <Card>
              <div className="mb-2 space-y-1.5">
                <p className="font-semibold">Ingresos contra costos totales</p>
                <Legend items={[{ label: "Ingresos", color: SERIES.income }, { label: "Costos totales", color: SERIES.expense, dashed: true }]} />
              </div>
              <div className="-ml-2 h-64" role="img" aria-label={`Las líneas se cruzan en ${r.needed} miembros`}>
                <ResponsiveContainer>
                  <LineChart data={chart} margin={{ top: 28, right: 16, left: 0, bottom: 16 }}>
                    <CartesianGrid stroke="var(--border)" vertical={false} />
                    <XAxis dataKey="x" type="number" domain={[0, "dataMax"]} {...chartAxis} label={{ value: "Miembros", position: "insideBottom", offset: -8, fill: "var(--text-2)", fontSize: 12 }} />
                    <YAxis width={56} tickFormatter={mxnShort} {...chartAxis} />
                    <Tooltip contentStyle={tooltipStyle} formatter={(val) => mxn(Number(val))} labelFormatter={(x) => `${x} miembros`} />
                    <ReferenceLine x={r.needed} stroke="var(--text-2)" strokeDasharray="3 3" label={{ value: `Equilibrio: ${r.needed}`, fill: "var(--text)", fontSize: 12, position: "top", offset: 8 }} />
                    {members > 0 && <ReferenceLine x={members} stroke="var(--orchid)" label={{ value: `Hoy: ${members}`, fill: "var(--text)", fontSize: 12, position: "insideTopLeft", offset: 6 }} />}
                    <Line type="linear" dataKey="revenue" name="Ingresos" stroke={SERIES.income} strokeWidth={2} dot={false} />
                    <Line type="linear" dataKey="costs" name="Costos totales" stroke={SERIES.expense} strokeWidth={2} strokeDasharray="6 4" dot={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </Card>
          )}
          <p className="text-xs text-ink-2">
            Margen de contribución = precio − costo variable. Punto de equilibrio = costos fijos ÷ margen de contribución, redondeado hacia arriba.
          </p>
        </div>
      </div>
    </div>
  );
}

function Stat({ label, value, tone, big }: { label: string; value: string; tone?: "good" | "bad"; big?: boolean }) {
  return (
    <Card className={cx("p-3", big && "bg-fire-fill/15")}>
      <p className="t-label">{label}</p>
      <p className={cx("mt-1 font-extrabold tabular-nums", big ? "text-2xl" : "text-lg", tone === "good" && "text-success", tone === "bad" && "text-danger")}>{value}</p>
    </Card>
  );
}
