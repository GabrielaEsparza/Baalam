import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Ban, CalendarClock, HandCoins, Paperclip, Plus, Receipt } from "lucide-react";
import { Button, Card, EmptyState, ErrorBox, Field, Input, Sheet, Spinner, Tabs, cx } from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { attachmentUrl, fin, newKey, post, type Aging, type Meta, type PayableRow, type ReceivableRow, type Upcoming } from "./api";
import { ExpenseForm } from "./ExpensesPage";
import { IncomeForm } from "./IncomesPage";
import {
  AccountSelect, ExportButtons, Header, METHODS, MoneyInput, Pill, ReasonSheet, SearchInput, Select, TextArea, TableWrap,
  dateTxt, defaultAccount, methodTxt, mxn, td, th, useMeta, useRefresh, useToday, validAmount,
} from "./ui";

const STATUS_FILTER = [
  { value: "open", label: "Abiertas" },
  { value: "overdue", label: "Vencidas" },
  { value: "paid", label: "Pagadas" },
  { value: "cancelled", label: "Canceladas" },
  { value: "all", label: "Todas" },
];

function AgingCards({ aging, total }: { aging: Aging[]; total: string }) {
  return (
    <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
      {aging.map((a) => (
        <Card key={a.key} className="p-3">
          <p className="t-label truncate">{a.label}</p>
          <p className={cx("mt-1 font-bold tabular-nums", a.key !== "current" && Number(a.amount) > 0 && "text-danger")}>{mxn(a.amount)}</p>
        </Card>
      ))}
      <Card className="bg-surface-2 p-3">
        <p className="t-label">Total</p>
        <p className="mt-1 font-extrabold tabular-nums">{mxn(total)}</p>
      </Card>
    </div>
  );
}

/* ================= Cuentas por cobrar ================= */
export function ReceivablesPage() {
  const { data: meta } = useMeta();
  const [status, setStatus] = useState("open");
  const [q, setQ] = useState("");
  const [form, setForm] = useState(false);
  const [sel, setSel] = useState<number | null>(null);
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["finance", "receivables", status, q],
    queryFn: () => fin<{ rows: ReceivableRow[]; aging: Aging[]; total: string }>("/receivables", { query: { status, q } }),
  });
  const row = data?.rows.find((r) => r.id === sel) ?? null;
  return (
    <div>
      <Header
        title="Cuentas por cobrar"
        sub="Solo adeudos reales: una membresía vencida no es deuda si no hay obligación de renovarla."
        right={
          <>
            <ExportButtons report="receivables" params={{ status }} />
            <Button size="sm" icon={Plus} disabled={!meta} onClick={() => setForm(true)}>Nuevo adeudo</Button>
          </>
        }
      />
      {data && <AgingCards aging={data.aging} total={data.total} />}
      <div className="mb-3 flex flex-wrap gap-2">
        <SearchInput value={q} onChange={setQ} placeholder="Buscar cliente o concepto…" />
        <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-full sm:w-44" aria-label="Estado">
          {STATUS_FILTER.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </Select>
      </div>
      {isLoading ? <Spinner /> : error ? <ErrorBox error={error} onRetry={refetch} /> : !data?.rows.length ? (
        <Card><EmptyState icon={HandCoins} text="No hay cuentas por cobrar con este filtro." /></Card>
      ) : (
        <TableWrap>
          <thead className="border-b border-line">
            <tr>
              <th className={th}>Cliente / concepto</th>
              <th className={cx(th, "text-right")}>Original</th>
              <th className={cx(th, "text-right")}>Pagado</th>
              <th className={cx(th, "text-right")}>Saldo</th>
              <th className={th}>Vence</th>
              <th className={th}>Estado</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {data.rows.map((r) => (
              <tr key={r.id} onClick={() => setSel(r.id)} className="cursor-pointer hover:bg-surface-2">
                <td className={td}>
                  <p className="font-semibold">{r.customer_name || "Sin nombre"}</p>
                  <p className="text-xs text-ink-2">{r.concept} · emitida {dateTxt(r.issued_on)}</p>
                </td>
                <td className={cx(td, "text-right")}>{mxn(r.original_amount)}</td>
                <td className={cx(td, "text-right")}>{mxn(Number(r.paid_amount) + Number(r.discount_amount))}</td>
                <td className={cx(td, "text-right font-bold")}>{mxn(r.balance)}</td>
                <td className={td}>
                  {dateTxt(r.due_on)}
                  {r.days_overdue > 0 && <p className="text-xs font-semibold text-danger">{r.days_overdue} días de atraso</p>}
                </td>
                <td className={td}><Pill status={r.status} /></td>
              </tr>
            ))}
          </tbody>
        </TableWrap>
      )}
      {meta && (
        <Sheet open={form} onClose={() => setForm(false)} title="Nueva cuenta por cobrar">
          {form && (
            <>
              <p className="mb-4 text-sm text-ink-2">
                Se reconoce el ingreso y queda pendiente de cobro. Si es de membresía y el miembro paga desde su ficha, el pago la liquida sola.
              </p>
              <IncomeForm meta={meta} receivable onDone={() => setForm(false)} />
            </>
          )}
        </Sheet>
      )}
      {meta && <ReceivableDetail row={row} meta={meta} onClose={() => setSel(null)} />}
    </div>
  );
}

function ReceivableDetail({ row, meta, onClose }: { row: ReceivableRow | null; meta: Meta; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const today = useToday();
  const [mode, setMode] = useState<"payment" | "discount">("payment");
  const [key, setKey] = useState(newKey);
  const [f, setF] = useState({ amount: "", date: today, method: "cash", money_account_id: defaultAccount(meta, "cash"), reference: "", notes: "" });
  const [cancelRec, setCancelRec] = useState(false);
  const [cancelPay, setCancelPay] = useState<number | null>(null);
  const reset = () => { setF({ amount: "", date: today, method: "cash", money_account_id: defaultAccount(meta, "cash"), reference: "", notes: "" }); setKey(newKey()); };
  const pay = useMutation({
    mutationFn: () => post(`/receivables/${row!.id}/payments`, { ...f, kind: mode, money_account_id: mode === "payment" ? f.money_account_id || null : null, method: mode === "payment" ? f.method : "", idempotency_key: key }),
    onSuccess: () => { toast(mode === "payment" ? "Abono registrado" : "Descuento registrado"); refresh(); reset(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const cancelR = useMutation({
    mutationFn: (reason: string) => post(`/receivables/${row!.id}/cancel`, { reason }),
    onSuccess: () => { toast("Cuenta cancelada"); refresh(); setCancelRec(false); onClose(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const cancelP = useMutation({
    mutationFn: (reason: string) => post(`/receivables/payments/${cancelPay}/cancel`, { reason }),
    onSuccess: () => { toast("Abono cancelado"); refresh(); setCancelPay(null); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  if (!row) return null;
  const open = ["pending", "partial", "overdue"].includes(row.status);
  const exceeds = Number(f.amount) > Number(row.balance);
  return (
    <>
      <Sheet open={!!row && !cancelRec && cancelPay === null} onClose={onClose} title={row.customer_name || row.concept}>
        <div className="space-y-4">
          <div className="grid grid-cols-3 gap-2 text-center">
            {[["Original", row.original_amount], ["Pagado", row.paid_amount], ["Saldo", row.balance]].map(([k, v]) => (
              <div key={k} className="rounded-btn bg-surface-2 p-2">
                <p className="t-label">{k}</p>
                <p className="font-bold tabular-nums">{mxn(v)}</p>
              </div>
            ))}
          </div>
          <p className="text-sm text-ink-2">
            {row.concept} · {row.category} · emitida {dateTxt(row.issued_on)} · vence {dateTxt(row.due_on)}
            {row.days_overdue > 0 && <b className="text-danger"> · {row.days_overdue} días de atraso</b>}
          </p>
          {row.status === "cancelled" && <p className="rounded-btn bg-surface-2 p-3 text-sm">Cancelada: {row.cancel_reason}</p>}
          <div>
            <p className="t-label mb-1.5">Historial de abonos</p>
            {row.payments.length === 0 ? <p className="text-sm text-ink-2">Sin abonos.</p> : (
              <ul className="divide-y divide-line rounded-btn border border-line text-sm">
                {row.payments.map((p) => (
                  <li key={p.id} className={cx("flex items-center gap-2 px-3 py-2", p.status === "cancelled" && "opacity-50 line-through")}>
                    <div className="min-w-0 flex-1">
                      <p>{p.kind === "discount" ? "Descuento autorizado" : `Abono · ${methodTxt(p.method)} · ${p.account}`}</p>
                      <p className="truncate text-xs text-ink-2">{dateTxt(p.date)}{p.reference && ` · ${p.reference}`}{p.notes && ` · ${p.notes}`}</p>
                    </div>
                    <b className="tabular-nums">{mxn(p.amount)}</b>
                    {p.status === "active" && !p.from_membership && (
                      <button aria-label="Cancelar abono" onClick={() => setCancelPay(p.id)} className="grid size-8 place-items-center rounded-full text-danger hover:bg-surface-2"><Ban className="size-4" /></button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
          {open && (
            <Card className="space-y-3 bg-surface-2 p-3">
              <Tabs<"payment" | "discount"> value={mode} onChange={setMode} options={[{ value: "payment", label: "Abono" }, { value: "discount", label: "Descuento" }]} />
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Importe" error={exceeds ? "Excede el saldo" : undefined}>
                  <MoneyInput value={f.amount} onChange={(v) => setF({ ...f, amount: v })} />
                </Field>
                <Field label="Fecha"><Input type="date" value={f.date} max={today} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
                {mode === "payment" && (
                  <>
                    <Field label="Método">
                      <Select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value, money_account_id: defaultAccount(meta, e.target.value) })}>
                        {METHODS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
                      </Select>
                    </Field>
                    <Field label="Cuenta de destino"><AccountSelect meta={meta} value={f.money_account_id} onChange={(v) => setF({ ...f, money_account_id: v })} /></Field>
                    <Field label="Referencia"><Input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
                  </>
                )}
              </div>
              <Field label={mode === "discount" ? "Quién lo autorizó y por qué" : "Notas"}>
                <TextArea value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} />
              </Field>
              <div className="flex gap-2">
                <Button variant="secondary" size="sm" onClick={() => setF({ ...f, amount: row.balance })}>Liquidar saldo</Button>
                <Button size="sm" className="flex-1" loading={pay.isPending}
                  disabled={!validAmount(f.amount) || exceeds || (mode === "payment" && !f.money_account_id) || (mode === "discount" && !f.notes.trim())}
                  onClick={() => pay.mutate()}>
                  Registrar {mode === "payment" ? "abono" : "descuento"}
                </Button>
              </div>
            </Card>
          )}
          {open && <Button variant="danger" full icon={Ban} onClick={() => setCancelRec(true)}>Cancelar adeudo</Button>}
        </div>
      </Sheet>
      <ReasonSheet open={cancelRec} title="Cancelar cuenta por cobrar" onClose={() => setCancelRec(false)} busy={cancelR.isPending}
        hint="El saldo pendiente se registra como descuento/devolución con su justificación." onConfirm={(r) => cancelR.mutate(r)} />
      <ReasonSheet open={cancelPay !== null} title="Cancelar abono" onClose={() => setCancelPay(null)} busy={cancelP.isPending} onConfirm={(r) => cancelP.mutate(r)} />
    </>
  );
}

/* ================= Cuentas por pagar ================= */
export function PayablesPage() {
  const { data: meta } = useMeta();
  const [status, setStatus] = useState("open");
  const [q, setQ] = useState("");
  const [form, setForm] = useState(false);
  const [sel, setSel] = useState<number | null>(null);
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["finance", "payables", status, q],
    queryFn: () => fin<{ rows: PayableRow[]; aging: Aging[]; total: string; upcoming: Upcoming[] }>("/payables", { query: { status, q } }),
  });
  const row = data?.rows.find((r) => r.id === sel) ?? null;
  return (
    <div>
      <Header
        title="Cuentas por pagar"
        sub="Obligaciones pendientes del gym. Pagarlas mueve caja sin volver a contar el gasto."
        right={
          <>
            <ExportButtons report="payables" params={{ status }} />
            <Button size="sm" icon={Plus} disabled={!meta} onClick={() => setForm(true)}>Nueva obligación</Button>
          </>
        }
      />
      {data && <AgingCards aging={data.aging} total={data.total} />}
      {data && data.upcoming.length > 0 && (
        <Card className="mb-4 p-3">
          <p className="mb-2 flex items-center gap-2 font-semibold"><CalendarClock className="size-4 text-orchid" /> Próximos vencimientos (30 días)</p>
          <ul className="divide-y divide-line text-sm">
            {data.upcoming.slice(0, 12).map((u, i) => (
              <li key={i} className="flex items-center gap-2 py-1.5">
                <span className={cx("w-24 shrink-0", u.overdue && "font-semibold text-danger")}>{dateTxt(u.date)}</span>
                <span className="min-w-0 flex-1 truncate">{u.concept}{u.supplier && ` · ${u.supplier}`}{u.kind === "recurring" && <span className="text-ink-2"> · programado</span>}</span>
                <b className="tabular-nums">{mxn(u.amount)}</b>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <div className="mb-3 flex flex-wrap gap-2">
        <SearchInput value={q} onChange={setQ} placeholder="Buscar proveedor o concepto…" />
        <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-full sm:w-44" aria-label="Estado">
          {STATUS_FILTER.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </Select>
      </div>
      {isLoading ? <Spinner /> : error ? <ErrorBox error={error} onRetry={refetch} /> : !data?.rows.length ? (
        <Card><EmptyState icon={Receipt} text="No hay obligaciones con este filtro." /></Card>
      ) : (
        <TableWrap>
          <thead className="border-b border-line">
            <tr>
              <th className={th}>Proveedor / concepto</th>
              <th className={cx(th, "text-right")}>Original</th>
              <th className={cx(th, "text-right")}>Pagado</th>
              <th className={cx(th, "text-right")}>Saldo</th>
              <th className={th}>Vence</th>
              <th className={th}>Estado</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {data.rows.map((r) => (
              <tr key={r.id} onClick={() => setSel(r.id)} className="cursor-pointer hover:bg-surface-2">
                <td className={td}>
                  <p className="font-semibold">{r.supplier || r.concept}</p>
                  <p className="text-xs text-ink-2">{r.supplier ? `${r.concept} · ` : ""}{r.category}{r.recurring && " · recurrente"}</p>
                </td>
                <td className={cx(td, "text-right")}>{mxn(r.original_amount)}</td>
                <td className={cx(td, "text-right")}>{mxn(r.paid_amount)}</td>
                <td className={cx(td, "text-right font-bold")}>{mxn(r.balance)}</td>
                <td className={td}>
                  {dateTxt(r.due_on)}
                  {r.days_overdue > 0 && <p className="text-xs font-semibold text-danger">{r.days_overdue} días de atraso</p>}
                </td>
                <td className={td}><Pill status={r.status} /></td>
              </tr>
            ))}
          </tbody>
        </TableWrap>
      )}
      {meta && (
        <Sheet open={form} onClose={() => setForm(false)} title="Nueva obligación por pagar">
          {form && <ExpenseForm meta={meta} payable onDone={() => setForm(false)} />}
        </Sheet>
      )}
      {meta && <PayableDetail row={row} meta={meta} onClose={() => setSel(null)} />}
    </div>
  );
}

function PayableDetail({ row, meta, onClose }: { row: PayableRow | null; meta: Meta; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const today = useToday();
  const [key, setKey] = useState(newKey);
  const blank = () => ({ amount: "", date: today, method: "transfer", money_account_id: (meta.settings.transfer_account ?? "") as number | "", reference: "", notes: "" });
  const [f, setF] = useState(blank);
  const [cancelPay, setCancelPay] = useState<number | null>(null);
  const pay = useMutation({
    mutationFn: () => post(`/payables/${row!.id}/payments`, { ...f, idempotency_key: key }),
    onSuccess: () => { toast("Pago registrado"); refresh(); setF(blank()); setKey(newKey()); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const cancelP = useMutation({
    mutationFn: (reason: string) => post(`/payables/payments/${cancelPay}/cancel`, { reason }),
    onSuccess: () => { toast("Pago cancelado"); refresh(); setCancelPay(null); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  if (!row) return null;
  const open = ["pending", "partial", "overdue"].includes(row.status);
  const exceeds = Number(f.amount) > Number(row.balance);
  return (
    <>
      <Sheet open={!!row && cancelPay === null} onClose={onClose} title={row.concept}>
        <div className="space-y-4">
          <div className="grid grid-cols-3 gap-2 text-center">
            {[["Original", row.original_amount], ["Pagado", row.paid_amount], ["Saldo", row.balance]].map(([k, v]) => (
              <div key={k} className="rounded-btn bg-surface-2 p-2">
                <p className="t-label">{k}</p>
                <p className="font-bold tabular-nums">{mxn(v)}</p>
              </div>
            ))}
          </div>
          <p className="text-sm text-ink-2">
            {row.supplier || "Sin proveedor"} · {row.category} · emitida {dateTxt(row.issued_on)} · vence {dateTxt(row.due_on)}
            {row.days_overdue > 0 && <b className="text-danger"> · {row.days_overdue} días de atraso</b>}
          </p>
          {row.attachment_id && (
            <a href={attachmentUrl(row.attachment_id)} target="_blank" rel="noreferrer" className="flex items-center gap-2 text-sm font-semibold text-orchid underline">
              <Paperclip className="size-4" /> Ver comprobante
            </a>
          )}
          <div>
            <p className="t-label mb-1.5">Historial de pagos</p>
            {row.payments.length === 0 ? <p className="text-sm text-ink-2">Sin pagos.</p> : (
              <ul className="divide-y divide-line rounded-btn border border-line text-sm">
                {row.payments.map((p) => (
                  <li key={p.id} className={cx("flex items-center gap-2 px-3 py-2", p.status === "cancelled" && "opacity-50 line-through")}>
                    <div className="min-w-0 flex-1">
                      <p>{methodTxt(p.method)} · {p.account}</p>
                      <p className="truncate text-xs text-ink-2">{dateTxt(p.date)}{p.reference && ` · ${p.reference}`}{p.notes && ` · ${p.notes}`}</p>
                    </div>
                    <b className="tabular-nums">{mxn(p.amount)}</b>
                    {p.status === "active" && (
                      <button aria-label="Cancelar pago" onClick={() => setCancelPay(p.id)} className="grid size-8 place-items-center rounded-full text-danger hover:bg-surface-2"><Ban className="size-4" /></button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
          {open && (
            <Card className="space-y-3 bg-surface-2 p-3">
              <p className="font-semibold">Registrar pago</p>
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Importe" error={exceeds ? "Excede el saldo" : undefined}><MoneyInput value={f.amount} onChange={(v) => setF({ ...f, amount: v })} /></Field>
                <Field label="Fecha"><Input type="date" value={f.date} max={today} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
                <Field label="Método">
                  <Select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>
                    {METHODS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
                  </Select>
                </Field>
                <Field label="Cuenta de origen"><AccountSelect meta={meta} value={f.money_account_id} onChange={(v) => setF({ ...f, money_account_id: v })} /></Field>
                <Field label="Referencia"><Input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
                <Field label="Notas"><Input value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
              </div>
              <div className="flex gap-2">
                <Button variant="secondary" size="sm" onClick={() => setF({ ...f, amount: row.balance })}>Liquidar</Button>
                <Button size="sm" className="flex-1" loading={pay.isPending} disabled={!validAmount(f.amount) || exceeds || !f.money_account_id} onClick={() => pay.mutate()}>
                  Registrar pago
                </Button>
              </div>
            </Card>
          )}
          {open && row.expense_id && <p className="text-xs text-ink-2">Para cancelar la obligación completa, cancela el egreso en la sección Egresos.</p>}
        </div>
      </Sheet>
      <ReasonSheet open={cancelPay !== null} title="Cancelar pago" onClose={() => setCancelPay(null)} busy={cancelP.isPending} onConfirm={(r) => cancelP.mutate(r)} />
    </>
  );
}
