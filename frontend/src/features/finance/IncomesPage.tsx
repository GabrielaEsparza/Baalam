import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowDownCircle, Ban, Link2, Paperclip, Plus, RefreshCw } from "lucide-react";
import { Button, Card, EmptyState, ErrorBox, Field, Input, Sheet, Spinner, Switch, cx } from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { attachmentUrl, fin, newKey, patch, post, type IncomeRow, type Meta } from "./api";
import {
  AccountSelect, AttachmentField, CategorySelect, ExportButtons, Header, METHODS, MoneyInput, PeriodFilter, Pill, ReasonSheet,
  SearchInput, Select, TextArea, dateTxt, defaultAccount, methodTxt, mxn, useMeta, useRefresh, useToday, usePeriod, validAmount,
} from "./ui";

interface IncomeList {
  rows: IncomeRow[];
  total: string;
}

export default function IncomesPage() {
  const [p] = usePeriod();
  const { data: meta } = useMeta();
  const [q, setQ] = useState("");
  const [cat, setCat] = useState<number | "">("");
  const [status, setStatus] = useState("all");
  const [form, setForm] = useState(false);
  const [detail, setDetail] = useState<IncomeRow | null>(null);
  const toast = useToast();
  const refresh = useRefresh();
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["finance", "incomes", p.start, p.end, q, cat, status],
    queryFn: () => fin<IncomeList>("/incomes", { query: { start: p.start, end: p.end, q, category_id: cat || undefined, status } }),
  });
  const sync = useMutation({
    mutationFn: () => post<{ imported: number }>("/incomes/sync-memberships"),
    onSuccess: (r) => {
      toast(r.imported ? `Se importaron ${r.imported} pagos de membresía` : "Todos los pagos de membresía ya estaban registrados");
      refresh();
    },
    onError: (e) => toast((e as Error).message, "error"),
  });

  return (
    <div>
      <Header
        title="Ingresos"
        sub="Los pagos de membresía registrados en la ficha de cada miembro aparecen aquí solos."
        right={
          <>
            <ExportButtons report="incomes" params={{ start: p.start, end: p.end }} />
            <Button size="sm" icon={Plus} onClick={() => setForm(true)} disabled={!meta}>
              Nuevo ingreso
            </Button>
          </>
        }
      />
      <PeriodFilter />
      <div className="mb-3 flex flex-wrap gap-2">
        <SearchInput value={q} onChange={setQ} placeholder="Buscar concepto o cliente…" />
        {meta && (
          <div className="w-full sm:w-56">
            <CategorySelect meta={meta} type="income" value={cat} onChange={setCat} includeInactive placeholder="Todas las categorías" />
          </div>
        )}
        <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-full sm:w-40" aria-label="Estado">
          <option value="all">Todos</option>
          <option value="active">Vigentes</option>
          <option value="cancelled">Cancelados</option>
        </Select>
      </div>
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorBox error={error} onRetry={refetch} />
      ) : !data?.rows.length ? (
        <Card>
          <EmptyState
            icon={ArrowDownCircle}
            text="No hay ingresos en este periodo."
            action={
              <Button variant="secondary" size="sm" icon={RefreshCw} loading={sync.isPending} onClick={() => sync.mutate()}>
                Importar pagos de membresías
              </Button>
            }
          />
        </Card>
      ) : (
        <>
          <Card className="mb-3 flex items-center justify-between p-3">
            <span className="t-label">Total vigente ({data.rows.filter((r) => r.status === "active").length})</span>
            <b className="text-lg tabular-nums">{mxn(data.total)}</b>
          </Card>
          <Card className="divide-y divide-line p-0">
            {data.rows.map((r) => (
              <button key={r.id} onClick={() => setDetail(r)} className={cx("flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-surface-2", r.status === "cancelled" && "opacity-50")}>
                <div className="min-w-0 flex-1">
                  <p className="truncate font-semibold">
                    {r.concept}
                    {r.customer_name && <span className="font-normal text-ink-2"> · {r.customer_name}</span>}
                  </p>
                  <p className="truncate text-xs text-ink-2">
                    {dateTxt(r.recognized_on)} · {r.category}
                    {r.from_membership && " · membresía"}
                    {r.service_end && ` · hasta ${dateTxt(r.service_end)}`}
                  </p>
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1">
                  <b className={cx("tabular-nums", r.status === "cancelled" && "line-through")}>{mxn(r.amount)}</b>
                  {r.status === "cancelled" ? <Pill status="cancelled" label="Cancelado" /> : r.receivable ? <Pill status={r.receivable.status} label={r.receivable.status === "paid" ? "Cobrado" : "Por cobrar"} /> : <Pill status="paid" label="Cobrado" />}
                </div>
              </button>
            ))}
          </Card>
          <div className="mt-3 text-right">
            <Button variant="ghost" size="sm" icon={RefreshCw} loading={sync.isPending} onClick={() => sync.mutate()}>
              Importar pagos de membresías anteriores
            </Button>
          </div>
        </>
      )}
      {meta && (
        <Sheet open={form} onClose={() => setForm(false)} title="Nuevo ingreso">
          {form && <IncomeForm meta={meta} onDone={() => setForm(false)} />}
        </Sheet>
      )}
      <IncomeDetail row={detail} onClose={() => setDetail(null)} />
    </div>
  );
}

/** Formulario de ingreso. Con `receivable` se registra como pendiente de cobro (cuenta por cobrar). */
export function IncomeForm({ meta, onDone, receivable = false }: { meta: Meta; onDone: () => void; receivable?: boolean }) {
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
    collected: !receivable,
    collected_on: today,
    due_on: "",
    customer_id: "" as number | "",
    customer_name: "",
    method: "cash",
    money_account_id: defaultAccount(meta, "cash"),
    reference: "",
    description: "",
    attachment: null as { id: number; name: string } | null,
  });
  const set = (patch: Partial<typeof f>) => setF((x) => ({ ...x, ...patch }));
  const save = useMutation({
    mutationFn: () =>
      post("/incomes", {
        concept: f.concept,
        category_id: f.category_id,
        amount: f.amount,
        recognized_on: f.recognized_on,
        service_end: f.spread && f.service_end ? f.service_end : null,
        collected: f.collected,
        collected_on: f.collected ? f.collected_on : null,
        due_on: !f.collected && f.due_on ? f.due_on : null,
        customer_id: f.customer_id || null,
        customer_name: f.customer_name,
        method: f.collected ? f.method : "",
        money_account_id: f.collected ? f.money_account_id || null : null,
        reference: f.reference,
        description: f.description,
        attachment_id: f.attachment?.id ?? null,
        idempotency_key: key,
      }),
    onSuccess: () => {
      toast(f.collected ? "Ingreso registrado" : "Cuenta por cobrar registrada");
      refresh();
      onDone();
    },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const errors = [
    !f.concept.trim() && "concepto",
    !f.category_id && "categoría",
    !validAmount(f.amount) && "importe",
    f.collected && !f.money_account_id && "cuenta de destino",
    f.collected && f.collected_on > today && "fecha de cobro futura",
    f.spread && (!f.service_end || f.service_end < f.recognized_on) && "fin del servicio",
  ].filter(Boolean);

  return (
    <div className="space-y-4">
      <Field label="Concepto">
        <Input value={f.concept} maxLength={120} onChange={(e) => set({ concept: e.target.value })} placeholder="Ej. Venta de proteína" />
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Categoría">
          <CategorySelect meta={meta} type="income" value={f.category_id} onChange={(v) => set({ category_id: v })} />
        </Field>
        <Field label="Importe (MXN)">
          <MoneyInput value={f.amount} onChange={(v) => set({ amount: v })} />
        </Field>
      </div>
      <Field label="Fecha de reconocimiento" hint="Cuándo se presta el servicio o se entrega el producto.">
        <Input type="date" value={f.recognized_on} onChange={(e) => set({ recognized_on: e.target.value })} />
      </Field>
      <Switch label="El servicio abarca varios meses (reconocer prorrateado)" checked={f.spread} onChange={(v) => set({ spread: v })} />
      {f.spread && (
        <Field label="Fin del servicio" hint="Ej. una membresía anual pagada por adelantado se reconoce mes a mes.">
          <Input type="date" value={f.service_end} min={f.recognized_on} onChange={(e) => set({ service_end: e.target.value })} />
        </Field>
      )}
      <Field label="Cliente (opcional)">
        <Select
          value={f.customer_id}
          onChange={(e) => {
            const id = e.target.value ? Number(e.target.value) : "";
            set({ customer_id: id, customer_name: id ? meta.members.find((m) => m.id === id)?.name ?? "" : f.customer_name });
          }}
        >
          <option value="">Sin miembro / otra persona</option>
          {meta.members.map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </Select>
      </Field>
      {!f.customer_id && (
        <Field label="Nombre del cliente (opcional)">
          <Input value={f.customer_name} maxLength={120} onChange={(e) => set({ customer_name: e.target.value })} />
        </Field>
      )}
      <Switch label="Ya se cobró" checked={f.collected} onChange={(v) => set({ collected: v })} />
      {f.collected ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Fecha de cobro">
            <Input type="date" value={f.collected_on} max={today} onChange={(e) => set({ collected_on: e.target.value })} />
          </Field>
          <Field label="Método de pago">
            <Select value={f.method} onChange={(e) => set({ method: e.target.value, money_account_id: defaultAccount(meta, e.target.value) })}>
              {METHODS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
            </Select>
          </Field>
          <Field label="Cuenta de destino">
            <AccountSelect meta={meta} value={f.money_account_id} onChange={(v) => set({ money_account_id: v })} />
          </Field>
          <Field label="Referencia de pago">
            <Input value={f.reference} maxLength={80} onChange={(e) => set({ reference: e.target.value })} placeholder="Folio, núm. de operación…" />
          </Field>
        </div>
      ) : (
        <Field label="Fecha de vencimiento" hint={`Si la dejas vacía: ${meta.settings.receivable_days} días después del reconocimiento.`}>
          <Input type="date" value={f.due_on} onChange={(e) => set({ due_on: e.target.value })} />
        </Field>
      )}
      <Field label="Descripción">
        <TextArea value={f.description} maxLength={300} onChange={(e) => set({ description: e.target.value })} />
      </Field>
      <AttachmentField value={f.attachment} onChange={(a) => set({ attachment: a })} />
      {errors.length > 0 && f.concept && <p className="text-sm text-danger">Revisa: {errors.join(", ")}.</p>}
      <Button full loading={save.isPending} disabled={errors.length > 0} onClick={() => save.mutate()}>
        Guardar
      </Button>
    </div>
  );
}

function IncomeDetail({ row, onClose }: { row: IncomeRow | null; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const [cancel, setCancel] = useState(false);
  const [edit, setEdit] = useState<{ concept: string; reference: string; description: string; customer_name: string } | null>(null);
  const done = () => {
    refresh();
    setCancel(false);
    setEdit(null);
    onClose();
  };
  const doCancel = useMutation({
    mutationFn: (reason: string) => post(`/incomes/${row!.id}/cancel`, { reason }),
    onSuccess: () => {
      toast("Ingreso cancelado con reversión");
      done();
    },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const save = useMutation({
    mutationFn: () => patch(`/incomes/${row!.id}`, edit),
    onSuccess: () => {
      toast("Cambios guardados");
      done();
    },
    onError: (e) => toast((e as Error).message, "error"),
  });
  if (!row) return null;
  const items: [string, React.ReactNode][] = [
    ["Categoría", row.category],
    ["Importe", <b key="a">{mxn(row.amount)}</b>],
    ["Reconocimiento", row.service_end ? `${dateTxt(row.recognized_on)} → ${dateTxt(row.service_end)} (prorrateado)` : dateTxt(row.recognized_on)],
    ["Cobro", row.collected_on ? `${dateTxt(row.collected_on)} · ${methodTxt(row.method)} · ${row.money_account}` : "Pendiente (cuenta por cobrar)"],
    ["Cliente", row.customer_name || "—"],
    ["Referencia", row.reference || "—"],
    ["Descripción", row.description || "—"],
    ["Registró", row.registered_by ?? "Sistema"],
  ];
  return (
    <>
      <Sheet open={!!row && !cancel} onClose={onClose} title={row.concept}>
        {edit ? (
          <div className="space-y-3">
            <p className="text-sm text-ink-2">Solo datos descriptivos. Para cambiar importes o fechas, cancela y vuelve a registrar.</p>
            <Field label="Concepto"><Input value={edit.concept} onChange={(e) => setEdit({ ...edit, concept: e.target.value })} /></Field>
            <Field label="Cliente"><Input value={edit.customer_name} onChange={(e) => setEdit({ ...edit, customer_name: e.target.value })} /></Field>
            <Field label="Referencia"><Input value={edit.reference} onChange={(e) => setEdit({ ...edit, reference: e.target.value })} /></Field>
            <Field label="Descripción"><TextArea value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></Field>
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
            {row.from_membership && (
              <p className="flex gap-2 text-sm text-ink-2">
                <Link2 className="size-4 shrink-0" /> Viene de un pago de membresía: se corrige desde la ficha del miembro.
              </p>
            )}
            {row.status === "active" && (
              <div className="flex gap-2">
                <Button variant="secondary" full onClick={() => setEdit({ concept: row.concept, reference: row.reference, description: row.description, customer_name: row.customer_name })}>
                  Editar datos
                </Button>
                {!row.from_membership && (
                  <Button variant="danger" full icon={Ban} onClick={() => setCancel(true)}>
                    Cancelar
                  </Button>
                )}
              </div>
            )}
          </div>
        )}
      </Sheet>
      <ReasonSheet open={cancel} title="Cancelar ingreso" onClose={() => setCancel(false)} busy={doCancel.isPending} onConfirm={(r) => doCancel.mutate(r)} />
    </>
  );
}
