import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Copy, Pencil, PiggyBank, Plus, Sparkles, Trash2 } from "lucide-react";
import { Button, Card, EmptyState, Field, Input, Sheet, Spinner, cx } from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { del, fin, post, put, type Meta } from "./api";
import { ExportButtons, Header, MoneyInput, Notice, Pill, Select, TableWrap, mxn, pctTxt, td, th, useMeta, useRefresh } from "./ui";

interface BudgetSummary { id: number; year: number; month: number | null; scenario: string; scenario_label: string; label: string; editable: boolean; items: number }
interface BudgetRow { category_id: number; category: string; type: string; budgeted: string; actual: string; diff: string; var_pct: number | null; used_pct: number | null; status: string; favorable: boolean }
interface BudgetDetail {
  id: number; year: number; month: number | null; scenario: string; label: string; notes: string; editable: boolean;
  rows: BudgetRow[];
  totals: Record<"income" | "expense", { budgeted: string; actual: string; diff: string; used_pct: number | null }>;
  result: { budgeted: string; actual: string };
  alerts: { category: string; status: string; used_pct: number | null; type: string }[];
  items: { category_id: number; amount: string }[];
}

const MONTHS = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"];
const SCEN = [
  { value: "base", label: "Base" },
  { value: "optimistic", label: "Optimista" },
  { value: "conservative", label: "Conservador" },
  { value: "pessimistic", label: "Pesimista" },
];
const SCEN_DEFAULTS: Record<string, [number, number]> = { optimistic: [10, -5], conservative: [-5, 0], pessimistic: [-15, 10] };

export default function BudgetsPage() {
  const { data: meta } = useMeta();
  const { data: list, isLoading } = useQuery({ queryKey: ["finance", "budgets"], queryFn: () => fin<BudgetSummary[]>("/budgets") });
  const [sel, setSel] = useState<number | null>(null);
  const [form, setForm] = useState<"new" | "edit" | null>(null);
  useEffect(() => {
    if (sel === null && list?.length) {
      const now = new Date();
      const cur = list.find((b) => b.year === now.getFullYear() && b.month === now.getMonth() + 1 && b.scenario === "base");
      setSel((cur ?? list[0]).id);
    }
  }, [list, sel]);
  return (
    <div>
      <Header
        title="Presupuestos"
        sub="Metas de ingresos y límites de gastos por categoría, comparados contra lo real."
        right={<Button size="sm" icon={Plus} disabled={!meta} onClick={() => setForm("new")}>Nuevo presupuesto</Button>}
      />
      {isLoading ? <Spinner /> : !list?.length ? (
        <Card><EmptyState icon={PiggyBank} text="Crea un presupuesto mensual o anual para comparar contra lo real." /></Card>
      ) : (
        <>
          <Select value={sel ?? ""} onChange={(e) => setSel(Number(e.target.value))} className="mb-4" aria-label="Presupuesto">
            {list.map((b) => <option key={b.id} value={b.id}>{b.label} ({b.items} categorías)</option>)}
          </Select>
          {sel && meta && <BudgetView id={sel} meta={meta} onEdit={() => setForm("edit")} onDeleted={() => setSel(null)} onCreated={setSel} />}
        </>
      )}
      {meta && <BudgetForm mode={form} id={sel} meta={meta} onClose={() => setForm(null)} onSaved={(id) => { setSel(id); setForm(null); }} />}
    </div>
  );
}

function BudgetView({ id, meta, onEdit, onDeleted, onCreated }: { id: number; meta: Meta; onEdit: () => void; onDeleted: () => void; onCreated: (id: number) => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const [dup, setDup] = useState<{ year: number; month: number | null; scenario: string; income_pct: string; expense_pct: string; title: string } | null>(null);
  const { data: b, isLoading } = useQuery({ queryKey: ["finance", "budget", id], queryFn: () => fin<BudgetDetail>(`/budgets/${id}`) });
  const doDup = useMutation({
    mutationFn: () => post<{ id: number }>(`/budgets/${id}/duplicate`, { ...dup, income_pct: dup!.income_pct || 0, expense_pct: dup!.expense_pct || 0 }),
    onSuccess: (r) => { toast("Presupuesto creado"); refresh(); setDup(null); onCreated(r.id); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const remove = useMutation({
    mutationFn: () => del(`/budgets/${id}`),
    onSuccess: () => { toast("Presupuesto eliminado"); refresh(); onDeleted(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  if (isLoading || !b) return <Spinner />;
  const nextPeriod = b.month ? (b.month === 12 ? { year: b.year + 1, month: 1 } : { year: b.year, month: b.month + 1 }) : { year: b.year + 1, month: null };
  void meta;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        <ExportButtons report="budget" params={{ budget_id: id }} />
        {b.editable && <Button size="sm" variant="secondary" icon={Pencil} onClick={onEdit}>Editar</Button>}
        <Button size="sm" variant="secondary" icon={Copy} onClick={() => setDup({ ...nextPeriod, scenario: b.scenario, income_pct: "0", expense_pct: "0", title: "Duplicar a otro periodo" })}>Duplicar</Button>
        {b.scenario === "base" && (
          <Button size="sm" variant="secondary" icon={Sparkles} onClick={() => setDup({ year: b.year, month: b.month, scenario: "optimistic", income_pct: "10", expense_pct: "-5", title: "Generar escenario" })}>Escenarios</Button>
        )}
        {b.editable && <Button size="sm" variant="danger" icon={Trash2} loading={remove.isPending} onClick={() => confirm("¿Eliminar este presupuesto?") && remove.mutate()}>Eliminar</Button>}
      </div>
      {!b.editable && <Notice tone="info">Este presupuesto es de un periodo pasado: solo lectura.</Notice>}
      {b.alerts.length > 0 && (
        <Notice>
          <b>Desviaciones:</b>{" "}
          {b.alerts.map((a) => `${a.category} (${a.status === "excedido" ? "excedido" : a.status === "al_limite" ? "al límite" : a.status === "por_debajo" ? "por debajo de la meta" : "sin presupuesto"}${a.used_pct !== null ? ` · ${pctTxt(a.used_pct)}` : ""})`).join(" · ")}
        </Notice>
      )}
      <div className="grid grid-cols-3 gap-2">
        {(["income", "expense"] as const).map((k) => (
          <Card key={k} className="p-3">
            <p className="t-label">{k === "income" ? "Ingresos" : "Gastos"}</p>
            <p className="mt-1 font-bold tabular-nums">{mxn(b.totals[k].actual)}</p>
            <p className="text-xs text-ink-2">de {mxn(b.totals[k].budgeted)} · {pctTxt(b.totals[k].used_pct)}</p>
          </Card>
        ))}
        <Card className="p-3">
          <p className="t-label">Resultado</p>
          <p className="mt-1 font-bold tabular-nums">{mxn(b.result.actual)}</p>
          <p className="text-xs text-ink-2">plan: {mxn(b.result.budgeted)}</p>
        </Card>
      </div>
      <TableWrap>
        <thead className="border-b border-line">
          <tr>
            <th className={th}>Categoría</th>
            <th className={cx(th, "text-right")}>Presupuesto</th>
            <th className={cx(th, "text-right")}>Real</th>
            <th className={cx(th, "text-right")}>Diferencia</th>
            <th className={cx(th, "text-right")}>Variación</th>
            <th className={th}>% utilizado</th>
            <th className={th}>Estado</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {(["income", "expense"] as const).map((type) => (
            <FragmentRows key={type} title={type === "income" ? "Ingresos" : "Gastos"} rows={b.rows.filter((r) => r.type === type)} />
          ))}
        </tbody>
      </TableWrap>
      <p className="text-xs text-ink-2">Superar un presupuesto de ingresos es favorable; superar uno de gastos, desfavorable.</p>
      <Sheet open={!!dup} onClose={() => setDup(null)} title={dup?.title ?? ""}>
        {dup && (
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Año"><Input inputMode="numeric" value={dup.year} onChange={(e) => setDup({ ...dup, year: Number(e.target.value.replace(/\D/g, "")) || dup.year })} /></Field>
              <Field label="Mes">
                <Select value={dup.month ?? ""} onChange={(e) => setDup({ ...dup, month: e.target.value ? Number(e.target.value) : null })}>
                  <option value="">Anual</option>
                  {MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
                </Select>
              </Field>
              <Field label="Escenario">
                <Select value={dup.scenario} onChange={(e) => {
                  const [i, x] = SCEN_DEFAULTS[e.target.value] ?? [0, 0];
                  setDup({ ...dup, scenario: e.target.value, income_pct: String(i), expense_pct: String(x) });
                }}>
                  {SCEN.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                </Select>
              </Field>
              <span />
              <Field label="Ajuste a ingresos (%)"><Input inputMode="decimal" value={dup.income_pct} onChange={(e) => setDup({ ...dup, income_pct: e.target.value.replace(/[^\d.-]/g, "") })} /></Field>
              <Field label="Ajuste a gastos (%)"><Input inputMode="decimal" value={dup.expense_pct} onChange={(e) => setDup({ ...dup, expense_pct: e.target.value.replace(/[^\d.-]/g, "") })} /></Field>
            </div>
            <Button full loading={doDup.isPending} onClick={() => doDup.mutate()}>Crear</Button>
          </div>
        )}
      </Sheet>
    </div>
  );
}

function FragmentRows({ title, rows }: { title: string; rows: BudgetRow[] }) {
  if (!rows.length) return null;
  return (
    <>
      <tr className="bg-surface-2"><td colSpan={7} className={cx(td, "font-semibold")}>{title}</td></tr>
      {rows.map((r) => {
        const used = r.used_pct ?? 0;
        const barColor = !r.favorable ? "var(--danger)" : ["al_limite", "en_camino"].includes(r.status) ? "var(--warning)" : "var(--success)";
        return (
          <tr key={r.category_id}>
            <td className={td}>{r.category}</td>
            <td className={cx(td, "text-right")}>{mxn(r.budgeted)}</td>
            <td className={cx(td, "text-right font-semibold")}>{mxn(r.actual)}</td>
            <td className={cx(td, "text-right", Number(r.diff) !== 0 && (r.favorable ? "text-success" : "text-danger"))}>{mxn(r.diff)}</td>
            <td className={cx(td, "text-right")}>{pctTxt(r.var_pct, true)}</td>
            <td className={cx(td, "min-w-[120px]")}>
              <div className="flex items-center gap-2">
                <div className="h-2 flex-1 rounded-full bg-surface-2"><div className="h-2 rounded-full" style={{ width: `${Math.min(100, used)}%`, background: barColor }} /></div>
                <span className="w-12 text-right text-xs">{pctTxt(r.used_pct)}</span>
              </div>
            </td>
            <td className={td}><Pill status={r.status} /></td>
          </tr>
        );
      })}
    </>
  );
}

function BudgetForm({ mode, id, meta, onClose, onSaved }: { mode: "new" | "edit" | null; id: number | null; meta: Meta; onClose: () => void; onSaved: (id: number) => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const now = new Date();
  const [head, setHead] = useState({ year: now.getFullYear(), month: (now.getMonth() + 1) as number | null, scenario: "base", notes: "" });
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  const { data: existing } = useQuery({ enabled: mode === "edit" && !!id, queryKey: ["finance", "budget", id], queryFn: () => fin<BudgetDetail>(`/budgets/${id}`) });
  useEffect(() => {
    if (mode === "edit" && existing) {
      setHead({ year: existing.year, month: existing.month, scenario: existing.scenario, notes: existing.notes });
      setAmounts(Object.fromEntries(existing.items.map((i) => [i.category_id, String(Number(i.amount))])));
    }
    if (mode === "new") setAmounts({});
  }, [mode, existing]);
  const items = Object.entries(amounts).filter(([, v]) => v !== "" && Number(v) >= 0).map(([k, v]) => ({ category_id: Number(k), amount: v }));
  const save = useMutation({
    mutationFn: async () => {
      if (mode === "edit") {
        await put(`/budgets/${id}`, { notes: head.notes, items });
        return id!;
      }
      return (await post<{ id: number }>("/budgets", { ...head, items })).id;
    },
    onSuccess: (bid) => { toast("Presupuesto guardado"); refresh(); onSaved(bid); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const cats = (type: "income" | "expense") => meta.categories.filter((c) => c.type === type && (c.active || amounts[c.id]));
  return (
    <Sheet open={!!mode} onClose={onClose} title={mode === "edit" ? "Editar presupuesto" : "Nuevo presupuesto"}>
      <div className="space-y-4">
        {mode === "new" && (
          <div className="grid grid-cols-3 gap-2">
            <Field label="Año"><Input inputMode="numeric" value={head.year} onChange={(e) => setHead({ ...head, year: Number(e.target.value.replace(/\D/g, "")) || head.year })} /></Field>
            <Field label="Mes">
              <Select value={head.month ?? ""} onChange={(e) => setHead({ ...head, month: e.target.value ? Number(e.target.value) : null })}>
                <option value="">Anual</option>
                {MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
              </Select>
            </Field>
            <Field label="Escenario">
              <Select value={head.scenario} onChange={(e) => setHead({ ...head, scenario: e.target.value })}>{SCEN.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}</Select>
            </Field>
          </div>
        )}
        {(["income", "expense"] as const).map((type) => (
          <div key={type}>
            <p className="t-label mb-2">{type === "income" ? "Metas de ingresos" : "Límites de gastos"}</p>
            <div className="divide-y divide-line rounded-btn border border-line">
              {cats(type).map((c) => (
                <label key={c.id} className="flex items-center gap-3 px-3 py-1.5">
                  <span className="min-w-0 flex-1 truncate text-sm">{c.name}</span>
                  <div className="w-36"><MoneyInput aria-label={c.name} value={amounts[c.id] ?? ""} onChange={(v) => setAmounts({ ...amounts, [c.id]: v })} /></div>
                </label>
              ))}
            </div>
          </div>
        ))}
        <Field label="Notas"><Input value={head.notes} onChange={(e) => setHead({ ...head, notes: e.target.value })} /></Field>
        <Button full loading={save.isPending} disabled={!items.length} onClick={() => save.mutate()}>Guardar</Button>
      </div>
    </Sheet>
  );
}
