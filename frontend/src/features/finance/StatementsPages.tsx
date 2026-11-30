import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";
import { Card, ErrorBox, Spinner, Tabs, cx } from "@/components/ui";
import { fin } from "./api";
import { ExportButtons, Header, Notice, PeriodFilter, TableWrap, dateTxt, mxn, pctTxt, td, th, usePeriod } from "./ui";

interface StatementRow { kind: "header" | "line" | "subtotal" | "total"; key: string; label: string; amount?: string; prev?: string; var_pct?: number | null; details?: { name: string; amount: string }[] }
interface Statement {
  rows: StatementRow[];
  prev_start: string;
  prev_end: string;
  metrics: Record<string, number | string | boolean | null>;
  preliminary: boolean;
  warnings: string[];
}

export function IncomeStatementPage() {
  const [p] = usePeriod();
  const [compare, setCompare] = useState<"previous" | "year">("previous");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["finance", "statement", p.start, p.end, compare],
    queryFn: () => fin<Statement>("/income-statement", { query: { start: p.start, end: p.end, compare } }),
  });
  const m = data?.metrics;
  return (
    <div>
      <Header
        title="Estado de resultados"
        sub="Base devengado: ingresos y gastos en el periodo al que corresponden, se hayan cobrado o pagado o no."
        right={<ExportButtons report="income_statement" params={{ start: p.start, end: p.end, compare }} />}
      />
      <PeriodFilter />
      <Tabs<"previous" | "year">
        className="mb-4"
        value={compare}
        onChange={setCompare}
        options={[{ value: "previous", label: "vs periodo anterior" }, { value: "year", label: "vs mismo periodo del año pasado" }]}
      />
      {isLoading ? <Spinner /> : error ? <ErrorBox error={error} onRetry={refetch} /> : data && m && (
        <>
          {data.preliminary && (
            <Notice>
              <b>Resultado preliminar.</b> {data.warnings.join(" ")}
            </Notice>
          )}
          <div className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-4">
            {[
              ["Margen bruto", pctTxt(m.gross_margin as number | null), pctTxt(m.prev_gross_margin as number | null)],
              ["Margen operativo", pctTxt(m.operating_margin as number | null), pctTxt(m.prev_operating_margin as number | null)],
              ["Margen neto", pctTxt(m.net_margin as number | null), pctTxt(m.prev_net_margin as number | null)],
              ["EBITDA", m.ebitda_available ? mxn(m.ebitda as string) : "Info. incompleta", mxn(m.prev_ebitda as string)],
            ].map(([k, v, prev]) => (
              <Card key={k} className="p-3">
                <p className="t-label">{k}</p>
                <p className="mt-1 text-lg font-extrabold tabular-nums">{v}</p>
                <p className="text-xs text-ink-2">Antes: {prev}</p>
              </Card>
            ))}
          </div>
          <TableWrap>
            <thead className="border-b border-line">
              <tr>
                <th className={th}>Concepto</th>
                <th className={cx(th, "text-right")}>Actual</th>
                <th className={cx(th, "text-right")}>Anterior</th>
                <th className={cx(th, "text-right")}>Var.</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r, i) => {
                if (r.kind === "header")
                  return <tr key={i} className="border-t border-line bg-surface-2"><td colSpan={4} className={cx(td, "font-semibold text-orchid")}>{r.label}</td></tr>;
                const hasDetails = (r.details?.length ?? 0) > 1 || (r.details?.length === 1 && r.details[0].name !== r.label);
                const strong = r.kind !== "line";
                return [
                  <tr key={i} className={cx(r.kind === "total" && "border-y border-line bg-fire-fill/15", strong && "font-bold")}>
                    <td className={cx(td, r.kind === "line" && "pl-6")}>
                      {hasDetails ? (
                        <button className="inline-flex items-center gap-1" onClick={() => setOpen({ ...open, [r.key]: !open[r.key] })} aria-expanded={!!open[r.key]}>
                          {r.label}
                          <ChevronDown className={cx("size-4 transition", open[r.key] && "rotate-180")} />
                        </button>
                      ) : r.label}
                    </td>
                    <td className={cx(td, "text-right", Number(r.amount) < 0 && "text-danger")}>{mxn(r.amount)}</td>
                    <td className={cx(td, "text-right text-ink-2")}>{mxn(r.prev)}</td>
                    <td className={cx(td, "text-right text-ink-2")}>{pctTxt(r.var_pct, true)}</td>
                  </tr>,
                  ...(hasDetails && open[r.key]
                    ? r.details!.map((d) => (
                        <tr key={`${i}-${d.name}`} className="text-ink-2">
                          <td className={cx(td, "pl-10 text-xs")}>{d.name}</td>
                          <td className={cx(td, "text-right text-xs")}>{mxn(d.amount)}</td>
                          <td colSpan={2} />
                        </tr>
                      ))
                    : []),
                ];
              })}
            </tbody>
          </TableWrap>
          <p className="mt-2 text-xs text-ink-2">
            Comparado contra {dateTxt(data.prev_start)} – {dateTxt(data.prev_end)}. No se inventan impuestos, costos ni depreciaciones: solo se muestra lo registrado.
          </p>
        </>
      )}
    </div>
  );
}

interface CashFlow {
  opening: string;
  inflows: string;
  outflows: string;
  net: string;
  closing: string;
  sections: { key: string; label: string; total: string; lines: { key: string; label: string; amount: string }[] }[];
  accounts: { id: number; name: string; opening: string; inflows: string; outflows: string; closing: string }[];
}

export function CashFlowPage() {
  const [p] = usePeriod();
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["finance", "cashflow", p.start, p.end],
    queryFn: () => fin<CashFlow>("/cash-flow", { query: { start: p.start, end: p.end } }),
  });
  return (
    <div>
      <Header
        title="Flujo de efectivo"
        sub="Método directo: solo dinero que realmente entró o salió. Las transferencias entre cuentas propias no cuentan."
        right={<ExportButtons report="cash_flow" params={{ start: p.start, end: p.end }} />}
      />
      <PeriodFilter />
      {isLoading ? <Spinner /> : error ? <ErrorBox error={error} onRetry={refetch} /> : data && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
            {[["Saldo inicial", data.opening], ["Entradas", data.inflows], ["Salidas", `-${data.outflows}`], ["Flujo neto", data.net], ["Saldo final", data.closing]].map(([k, v]) => (
              <Card key={k} className="p-3">
                <p className="t-label">{k}</p>
                <p className={cx("mt-1 font-extrabold tabular-nums", Number(v) < 0 && "text-danger")}>{mxn(v)}</p>
              </Card>
            ))}
          </div>
          <TableWrap>
            <tbody>
              <tr className="font-bold"><td className={td}>Saldo inicial de efectivo</td><td className={cx(td, "text-right")}>{mxn(data.opening)}</td></tr>
              {data.sections.map((s) => [
                <tr key={s.key} className="border-t border-line bg-surface-2"><td colSpan={2} className={cx(td, "font-semibold text-orchid")}>{s.label}</td></tr>,
                ...s.lines.map((l) => (
                  <tr key={l.key}>
                    <td className={cx(td, "pl-6")}>{l.label}</td>
                    <td className={cx(td, "text-right", Number(l.amount) < 0 && "text-danger", Number(l.amount) === 0 && "text-ink-2")}>{mxn(l.amount)}</td>
                  </tr>
                )),
                <tr key={`${s.key}-t`} className="font-bold"><td className={td}>Flujo neto de {s.label.toLowerCase()}</td><td className={cx(td, "text-right")}>{mxn(s.total)}</td></tr>,
              ])}
              <tr className="border-t border-line"><td className={td}>Total de entradas</td><td className={cx(td, "text-right")}>{mxn(data.inflows)}</td></tr>
              <tr><td className={td}>Total de salidas</td><td className={cx(td, "text-right")}>{mxn(-Number(data.outflows))}</td></tr>
              <tr className="border-y border-line bg-fire-fill/15 font-bold"><td className={td}>Flujo neto de efectivo</td><td className={cx(td, "text-right")}>{mxn(data.net)}</td></tr>
              <tr className="bg-fire-fill/15 font-bold"><td className={td}>Saldo final de efectivo</td><td className={cx(td, "text-right")}>{mxn(data.closing)}</td></tr>
            </tbody>
          </TableWrap>
          <h2 className="font-semibold">Saldos por cuenta</h2>
          <TableWrap>
            <thead className="border-b border-line">
              <tr>
                <th className={th}>Cuenta</th>
                <th className={cx(th, "text-right")}>Inicial</th>
                <th className={cx(th, "text-right")}>Entradas</th>
                <th className={cx(th, "text-right")}>Salidas</th>
                <th className={cx(th, "text-right")}>Final</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {data.accounts.map((a) => (
                <tr key={a.id}>
                  <td className={cx(td, "font-medium")}>{a.name}</td>
                  <td className={cx(td, "text-right")}>{mxn(a.opening)}</td>
                  <td className={cx(td, "text-right")}>{mxn(a.inflows)}</td>
                  <td className={cx(td, "text-right")}>{mxn(a.outflows)}</td>
                  <td className={cx(td, "text-right font-bold")}>{mxn(a.closing)}</td>
                </tr>
              ))}
            </tbody>
          </TableWrap>
          <p className="text-xs text-ink-2">Por cuenta sí se ven las transferencias internas; en el consolidado se anulan.</p>
        </div>
      )}
    </div>
  );
}
