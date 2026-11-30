import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowUpCircle, Ban, Paperclip, Pencil, Plus, Repeat, Tags } from "lucide-react";
import { Button, Card, EmptyState, ErrorBox, Field, Input, Sheet, Spinner, Switch, Tabs, cx } from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { attachmentUrl, fin, newKey, patch, post, put, type Category, type ExpenseRow, type Meta } from "./api";
import {
  AccountSelect, AttachmentField, CategorySelect, ExportButtons, Header, METHODS, MoneyInput, PeriodFilter, Pill, ReasonSheet,
  SearchInput, Select, TextArea, dateTxt, methodTxt, mxn, useMeta, useRefresh, useToday, usePeriod, validAmount,
} from "./ui";

type Tab = "list" | "recurring" | "categories";

export default function ExpensesPage() {
  const [tab, setTab] = useState<Tab>("list");
  const { data: meta } = useMeta();
  const [form, setForm] = useState(false);
  const [p] = usePeriod();
  return (
    <div>
      <Header
        title="Egresos"
        sub="Gastos fijos y variables. La compra de maquinaria va en Activos, no aquí."
        right={
          <>
            <ExportButtons report="expenses" params={{ start: p.start, end: p.end }} />
            <Button size="sm" icon={Plus} onClick={() => setForm(true)} disabled={!meta}>
              Nuevo egreso
            </Button>
          </>
        }
      />
      <Tabs<Tab>
        className="mb-4"
        value={tab}
        onChange={setTab}
        options={[
          { value: "list", label: "Egresos" },
          { value: "recurring", label: "Recurrentes" },
          { value: "categories", label: "Categorías" },
        ]}
      />
      {tab === "list" && <ExpenseList />}
      {tab === "recurring" && meta && <RecurringTab meta={meta} />}
      {tab === "categories" && meta && <CategoriesTab meta={meta} />}
      {meta && (
        <Sheet open={form} onClose={() => setForm(false)} title="Nuevo egreso">
          {form && <ExpenseForm meta={meta} onDone={() => setForm(false)} />}
        </Sheet>
      )}
    </div>
  );
}

function ExpenseList() {
  const [p] = usePeriod();
  const { data: meta } = useMeta();
  const [q, setQ] = useState("");
  const [cat, setCat] = useState<number | "">("");
  const [cls, setCls] = useState("");
  const [detail, setDetail] = useState<ExpenseRow | null>(null);
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["finance", "expenses", p.start, p.end, q, cat, cls],
    queryFn: () => fin<{ rows: ExpenseRow[]; total: string }>("/expenses", { query: { start: p.start, end: p.end, q, category_id: cat || undefined, classification: cls } }),
  });
  return (
    <>
      <PeriodFilter />
      <div className="mb-3 flex flex-wrap gap-2">
        <SearchInput value={q} onChange={setQ} placeholder="Buscar concepto o proveedor…" />
        {meta && (
          <div className="w-full sm:w-56">
            <CategorySelect meta={meta} type="expense" value={cat} onChange={setCat} includeInactive placeholder="Todas las categorías" />
          </div>
        )}
        <Select value={cls} onChange={(e) => setCls(e.target.value)} className="w-full sm:w-40" aria-label="Clasificación">
          <option value="">Fijos y variables</option>
          <option value="fixed">Fijos</option>
          <option value="variable">Variables</option>
        </Select>
      </div>
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorBox error={error} onRetry={refetch} />
      ) : !data?.rows.length ? (
        <Card><EmptyState icon={ArrowUpCircle} text="No hay egresos en este periodo." /></Card>
      ) : (
        <>
          <Card className="mb-3 flex items-center justify-between p-3">
            <span className="t-label">Total vigente</span>
            <b className="text-lg tabular-nums">{mxn(data.total)}</b>
          </Card>
          <Card className="divide-y divide-line p-0">
            {data.rows.map((r) => (
              <button key={r.id} onClick={() => setDetail(r)} className={cx("flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-surface-2", r.status === "cancelled" && "opacity-50")}>
                <div className="min-w-0 flex-1">
                  <p className="truncate font-semibold">
                    {r.concept}
                    {r.supplier && <span className="font-normal text-ink-2"> · {r.supplier}</span>}
                  </p>
                  <p className="truncate text-xs text-ink-2">
                    {dateTxt(r.recognized_on)} · {r.category} · {r.classification === "fixed" ? "Fijo" : "Variable"}
                    {r.recurring_id && " · recurrente"}
                  </p>
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1">
                  <b className={cx("tabular-nums", r.status === "cancelled" && "line-through")}>{mxn(r.amount)}</b>
                  <Pill status={r.payment_status} label={r.payment_status === "paid" ? "Pagado" : r.payment_status === "cancelled" ? "Cancelado" : undefined} />
                </div>
              </button>
            ))}
          </Card>
        </>
      )}
      <ExpenseDetail row={detail} onClose={() => setDetail(null)} />
    </>
  );
}

/** Formulario de egreso. Con `payable` se registra como obligación por pagar. */
export function ExpenseForm({ meta, onDone, payable = false }: { meta: Meta; onDone: () => void; payable?: boolean }) {
  const today = useToday();
  const toast = useToast();
  const refresh = useRefresh();
  const [key] = useState(newKey);
  const [f, setF] = useState({
    concept: "",
    category_id: "" as number | "",
    amount: "",
    recognized_on: today,
    spread: false,
    service_end: "",
    paid: !payable,
    paid_on: today,
    due_on: "",
    supplier: "",
    method: "transfer",
    money_account_id: (meta.settings.transfer_account ?? "") as number | "",
    reference: "",
    notes: "",
    attachment: null as { id: number; name: string } | null,
  });
  const set = (x: Partial<typeof f>) => setF((s) => ({ ...s, ...x }));
  const cat = meta.categories.find((c) => c.id === f.category_id);
  const save = useMutation({
    mutationFn: () =>
      post("/expenses", {
        concept: f.concept,
        category_id: f.category_id,
        amount: f.amount,
        recognized_on: f.recognized_on,
        service_end: f.spread && f.service_end ? f.service_end : null,
        paid: f.paid,
        paid_on: f.paid ? f.paid_on : null,
        due_on: !f.paid ? f.due_on || f.recognized_on : null,
        supplier: f.supplier,
        method: f.paid ? f.method : "",
        money_account_id: f.paid ? f.money_account_id || null : null,
        reference: f.reference,
        notes: f.notes,
        attachment_id: f.attachment?.id ?? null,
        idempotency_key: key,
      }),
    onSuccess: () => {
      toast(f.paid ? "Egreso registrado" : "Obligación por pagar registrada");
      refresh();
      onDone();
    },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const errors = [
    !f.concept.trim() && "concepto",
    !f.category_id && "categoría",
    !validAmount(f.amount) && "importe",
    f.paid && !f.money_account_id && "cuenta de origen",
    f.paid && f.paid_on > today && "fecha de pago futura",
    f.spread && (!f.service_end || f.service_end < f.recognized_on) && "fin del periodo",
  ].filter(Boolean);
  return (
    <div className="space-y-4">
      <Field label="Concepto">
        <Input value={f.concept} maxLength={120} onChange={(e) => set({ concept: e.target.value })} placeholder="Ej. Recibo de luz de octubre" />
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Categoría" hint={cat ? `Clasificación: gasto ${cat.classification === "fixed" ? "fijo" : "variable"} · ${cat.line_label}` : undefined}>
          <CategorySelect meta={meta} type="expense" value={f.category_id} onChange={(v) => set({ category_id: v })} />
        </Field>
        <Field label="Importe (MXN)">
          <MoneyInput value={f.amount} onChange={(v) => set({ amount: v })} />
        </Field>
        <Field label="Fecha de reconocimiento" hint="Mes al que corresponde el gasto.">
          <Input type="date" value={f.recognized_on} onChange={(e) => set({ recognized_on: e.target.value })} />
        </Field>
        <Field label="Proveedor">
          <Input value={f.supplier} maxLength={120} onChange={(e) => set({ supplier: e.target.value })} />
        </Field>
      </div>
      <Switch label="Cubre varios meses (p. ej. seguro anual): prorratear" checked={f.spread} onChange={(v) => set({ spread: v })} />
      {f.spread && (
        <Field label="Fin del periodo cubierto">
          <Input type="date" value={f.service_end} min={f.recognized_on} onChange={(e) => set({ service_end: e.target.value })} />
        </Field>
      )}
      <Switch label="Ya se pagó" checked={f.paid} onChange={(v) => set({ paid: v })} />
      {f.paid ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Fecha de pago">
            <Input type="date" value={f.paid_on} max={today} onChange={(e) => set({ paid_on: e.target.value })} />
          </Field>
          <Field label="Método de pago">
            <Select value={f.method} onChange={(e) => set({ method: e.target.value })}>
              {METHODS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
            </Select>
          </Field>
          <Field label="Cuenta de origen">
            <AccountSelect meta={meta} value={f.money_account_id} onChange={(v) => set({ money_account_id: v })} />
          </Field>
          <Field label="Referencia">
            <Input value={f.reference} maxLength={80} onChange={(e) => set({ reference: e.target.value })} placeholder="Folio de factura…" />
          </Field>
        </div>
      ) : (
        <Field label="Fecha de vencimiento">
          <Input type="date" value={f.due_on || f.recognized_on} onChange={(e) => set({ due_on: e.target.value })} />
        </Field>
      )}
      <Field label="Observaciones">
        <TextArea value={f.notes} maxLength={300} onChange={(e) => set({ notes: e.target.value })} />
      </Field>
      <AttachmentField value={f.attachment} onChange={(a) => set({ attachment: a })} />
      {errors.length > 0 && f.concept && <p className="text-sm text-danger">Revisa: {errors.join(", ")}.</p>}
      <Button full loading={save.isPending} disabled={errors.length > 0} onClick={() => save.mutate()}>
        Guardar
      </Button>
    </div>
  );
}

function ExpenseDetail({ row, onClose }: { row: ExpenseRow | null; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const [cancel, setCancel] = useState(false);
  const [edit, setEdit] = useState<{ concept: string; supplier: string; reference: string; notes: string } | null>(null);
  const done = () => {
    refresh();
    setCancel(false);
    setEdit(null);
    onClose();
  };
  const doCancel = useMutation({
    mutationFn: (reason: string) => post(`/expenses/${row!.id}/cancel`, { reason }),
    onSuccess: () => { toast("Egreso cancelado con reversión"); done(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const save = useMutation({
    mutationFn: () => patch(`/expenses/${row!.id}`, edit),
    onSuccess: () => { toast("Cambios guardados"); done(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  if (!row) return null;
  const items: [string, React.ReactNode][] = [
    ["Categoría", `${row.category} · ${row.classification === "fixed" ? "Fijo" : "Variable"}`],
    ["Importe", <b key="a">{mxn(row.amount)}</b>],
    ["Reconocimiento", row.service_end ? `${dateTxt(row.recognized_on)} → ${dateTxt(row.service_end)} (prorrateado)` : dateTxt(row.recognized_on)],
    ["Pago", row.paid_on ? `${dateTxt(row.paid_on)} · ${methodTxt(row.method)} · ${row.money_account ?? ""}` : `Pendiente · saldo ${mxn(row.balance)}`],
    ["Vencimiento", dateTxt(row.due_on)],
    ["Proveedor", row.supplier || "—"],
    ["Referencia", row.reference || "—"],
    ["Observaciones", row.notes || "—"],
    ["Recurrente", row.recurring_id ? "Sí" : "No"],
  ];
  return (
    <>
      <Sheet open={!!row && !cancel} onClose={onClose} title={row.concept}>
        {edit ? (
          <div className="space-y-3">
            <p className="text-sm text-ink-2">Solo datos descriptivos. Para cambiar importes o fechas, cancela y vuelve a registrar.</p>
            <Field label="Concepto"><Input value={edit.concept} onChange={(e) => setEdit({ ...edit, concept: e.target.value })} /></Field>
            <Field label="Proveedor"><Input value={edit.supplier} onChange={(e) => setEdit({ ...edit, supplier: e.target.value })} /></Field>
            <Field label="Referencia"><Input value={edit.reference} onChange={(e) => setEdit({ ...edit, reference: e.target.value })} /></Field>
            <Field label="Observaciones"><TextArea value={edit.notes} onChange={(e) => setEdit({ ...edit, notes: e.target.value })} /></Field>
            <Button full loading={save.isPending} onClick={() => save.mutate()}>Guardar</Button>
          </div>
        ) : (
          <div className="space-y-4">
            {row.status === "cancelled" && <p className="rounded-btn bg-surface-2 p-3 text-sm">Cancelado: {row.cancel_reason}</p>}
            <dl className="divide-y divide-line text-sm">
              {items.map(([k, v]) => (
                <div key={k} className="flex justify-between gap-4 py-2">
                  <dt className="text-ink-2">{k}</dt>
                  <dd className="text-right">{v}</dd>
                </div>
              ))}
            </dl>
            {row.attachment_id && (
              <a href={attachmentUrl(row.attachment_id)} target="_blank" rel="noreferrer" className="flex items-center gap-2 text-sm font-semibold text-orchid underline">
                <Paperclip className="size-4" /> Ver comprobante
              </a>
            )}
            {row.payable_id && row.status === "active" && row.payment_status !== "paid" && (
              <p className="text-sm text-ink-2">Para registrar el pago ve a <b>Cuentas por pagar</b>.</p>
            )}
            {row.status === "active" && (
              <div className="flex gap-2">
                <Button variant="secondary" full onClick={() => setEdit({ concept: row.concept, supplier: row.supplier, reference: row.reference, notes: row.notes })}>
                  Editar datos
                </Button>
                <Button variant="danger" full icon={Ban} onClick={() => setCancel(true)}>Cancelar</Button>
              </div>
            )}
          </div>
        )}
      </Sheet>
      <ReasonSheet open={cancel} title="Cancelar egreso" onClose={() => setCancel(false)} busy={doCancel.isPending} onConfirm={(r) => doCancel.mutate(r)} />
    </>
  );
}

/* ---------------- Gastos recurrentes ---------------- */
interface Recurring {
  id: number;
  concept: string;
  category_id: number;
  category: string;
  amount: string;
  supplier: string;
  frequency: string;
  frequency_label: string;
  start_date: string;
  end_date: string | null;
  notes: string;
  active: boolean;
  next_date: string | null;
  generated: number;
}

function RecurringTab({ meta }: { meta: Meta }) {
  const toast = useToast();
  const refresh = useRefresh();
  const today = useToday();
  const { data, isLoading } = useQuery({ queryKey: ["finance", "recurring"], queryFn: () => fin<Recurring[]>("/recurring") });
  const [edit, setEdit] = useState<(Omit<Recurring, "id" | "category" | "frequency_label" | "next_date" | "generated" | "category_id"> & { id?: number; category_id: number | "" }) | null>(null);
  const save = useMutation({
    mutationFn: () => {
      const { id, ...body } = edit!;
      const payload = { ...body, end_date: body.end_date || null };
      return id ? put(`/recurring/${id}`, payload) : post("/recurring", payload);
    },
    onSuccess: () => { toast("Gasto recurrente guardado"); refresh(); setEdit(null); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const gen = useMutation({
    mutationFn: () => post<{ created: number }>("/recurring/generate"),
    onSuccess: (r) => { toast(r.created ? `Se generaron ${r.created} obligaciones` : "No hay obligaciones nuevas"); refresh(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  return (
    <div>
      <p className="mb-3 text-sm text-ink-2">
        Cada periodo se crea una cuenta por pagar en su fecha (nunca se duplica). Las próximas se ven en Cuentas por pagar.
      </p>
      <div className="mb-3 flex flex-wrap gap-2">
        <Button size="sm" icon={Plus} onClick={() => setEdit({ concept: "", category_id: "", amount: "", supplier: "", frequency: "monthly", start_date: today, end_date: "", notes: "", active: true })}>
          Nuevo recurrente
        </Button>
        <Button size="sm" variant="secondary" icon={Repeat} loading={gen.isPending} onClick={() => gen.mutate()}>
          Generar obligaciones pendientes
        </Button>
      </div>
      {isLoading ? <Spinner /> : !data?.length ? (
        <Card><EmptyState icon={Repeat} text="Sin gastos recurrentes. Ej.: renta mensual, nómina quincenal, internet." /></Card>
      ) : (
        <Card className="divide-y divide-line p-0">
          {data.map((r) => (
            <button key={r.id} onClick={() => setEdit({ ...r, end_date: r.end_date ?? "" })} className={cx("flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-surface-2", !r.active && "opacity-50")}>
              <div className="min-w-0 flex-1">
                <p className="truncate font-semibold">{r.concept}</p>
                <p className="truncate text-xs text-ink-2">
                  {r.frequency_label} · {r.category} · {r.active ? (r.next_date ? `próximo: ${dateTxt(r.next_date)}` : "sin próximas fechas") : "inactivo"} · {r.generated} generados
                </p>
              </div>
              <b className="tabular-nums">{mxn(r.amount)}</b>
            </button>
          ))}
        </Card>
      )}
      <Sheet open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Editar recurrente" : "Nuevo gasto recurrente"}>
        {edit && (
          <div className="space-y-4">
            <Field label="Concepto"><Input value={edit.concept} onChange={(e) => setEdit({ ...edit, concept: e.target.value })} /></Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Categoría"><CategorySelect meta={meta} type="expense" value={edit.category_id} onChange={(v) => setEdit({ ...edit, category_id: v })} /></Field>
              <Field label="Importe"><MoneyInput value={edit.amount} onChange={(v) => setEdit({ ...edit, amount: v })} /></Field>
              <Field label="Periodicidad">
                <Select value={edit.frequency} onChange={(e) => setEdit({ ...edit, frequency: e.target.value })}>
                  <option value="weekly">Semanal</option>
                  <option value="monthly">Mensual</option>
                  <option value="quarterly">Trimestral</option>
                  <option value="yearly">Anual</option>
                </Select>
              </Field>
              <Field label="Proveedor"><Input value={edit.supplier} onChange={(e) => setEdit({ ...edit, supplier: e.target.value })} /></Field>
              <Field label="Primera fecha"><Input type="date" value={edit.start_date} onChange={(e) => setEdit({ ...edit, start_date: e.target.value })} /></Field>
              <Field label="Termina (opcional)"><Input type="date" value={edit.end_date ?? ""} onChange={(e) => setEdit({ ...edit, end_date: e.target.value })} /></Field>
            </div>
            <Field label="Notas"><TextArea value={edit.notes} onChange={(e) => setEdit({ ...edit, notes: e.target.value })} /></Field>
            <Switch label="Activo" checked={edit.active} onChange={(v) => setEdit({ ...edit, active: v })} />
            <Button full loading={save.isPending} disabled={!edit.concept.trim() || !edit.category_id || !validAmount(String(edit.amount))} onClick={() => save.mutate()}>
              Guardar
            </Button>
          </div>
        )}
      </Sheet>
    </div>
  );
}

/* ---------------- Categorías ---------------- */
function CategoriesTab({ meta }: { meta: Meta }) {
  const toast = useToast();
  const refresh = useRefresh();
  const [edit, setEdit] = useState<{ id?: number; name: string; type: "income" | "expense"; line: string; classification: string; active: boolean } | null>(null);
  const save = useMutation({
    mutationFn: () => {
      const { id, ...body } = edit!;
      return id ? put(`/categories/${id}`, body) : post("/categories", body);
    },
    onSuccess: () => { toast("Categoría guardada"); refresh(); setEdit(null); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const group = (type: "income" | "expense", title: string) => (
    <div>
      <div className="mb-2 mt-4 flex items-center justify-between">
        <h2 className="font-semibold">{title}</h2>
        <Button size="sm" variant="secondary" icon={Plus} onClick={() => setEdit({ name: "", type, line: meta.lines[type][0].value, classification: type === "expense" ? "variable" : "", active: true })}>
          Nueva
        </Button>
      </div>
      <Card className="divide-y divide-line p-0">
        {meta.categories.filter((c) => c.type === type).map((c: Category) => (
          <div key={c.id} className={cx("flex items-center gap-3 px-4 py-2.5", !c.active && "opacity-50")}>
            <div className="min-w-0 flex-1">
              <p className="truncate font-medium">{c.name}</p>
              <p className="truncate text-xs text-ink-2">
                {c.line_label}
                {type === "expense" && ` · ${c.classification === "fixed" ? "Fijo" : "Variable"}`}
                {!c.active && " · desactivada"}
              </p>
            </div>
            <button aria-label={`Editar ${c.name}`} onClick={() => setEdit({ id: c.id, name: c.name, type: c.type, line: c.line, classification: c.classification, active: c.active })} className="grid size-9 place-items-center rounded-full hover:bg-surface-2">
              <Pencil className="size-4" />
            </button>
          </div>
        ))}
      </Card>
    </div>
  );
  return (
    <div>
      <p className="flex gap-2 text-sm text-ink-2"><Tags className="size-4 shrink-0" /> Desactivar una categoría la oculta para registros nuevos; los anteriores se conservan.</p>
      {group("expense", "Categorías de egresos")}
      {group("income", "Categorías de ingresos")}
      <Sheet open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Editar categoría" : "Nueva categoría"}>
        {edit && (
          <div className="space-y-4">
            <Field label="Nombre"><Input value={edit.name} maxLength={80} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
            <Field label="Renglón del estado de resultados">
              <Select value={edit.line} onChange={(e) => setEdit({ ...edit, line: e.target.value })}>
                {meta.lines[edit.type].map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
              </Select>
            </Field>
            {edit.type === "expense" && (
              <Field label="Clasificación">
                <Select value={edit.classification} onChange={(e) => setEdit({ ...edit, classification: e.target.value })}>
                  <option value="fixed">Gasto fijo</option>
                  <option value="variable">Gasto variable</option>
                </Select>
              </Field>
            )}
            <Switch label="Activa" checked={edit.active} onChange={(v) => setEdit({ ...edit, active: v })} />
            <Button full loading={save.isPending} disabled={!edit.name.trim()} onClick={() => save.mutate()}>Guardar</Button>
          </div>
        )}
      </Sheet>
    </div>
  );
}
