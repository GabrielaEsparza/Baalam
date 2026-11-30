import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Ban, Building2, Calculator, Plus } from "lucide-react";
import { Button, Card, EmptyState, ErrorBox, Field, Input, Sheet, Spinner, cx } from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { fin, newKey, post, type Meta } from "./api";
import { AccountSelect, AttachmentField, Header, MoneyInput, Notice, Pill, ReasonSheet, Select, TableWrap, TextArea, dateTxt, mxn, td, th, useMeta, useRefresh, useToday, validAmount } from "./ui";

interface Asset {
  id: number;
  name: string;
  category: string;
  category_label: string;
  acquired_on: string;
  cost: string;
  residual_value: string;
  useful_life_months: number;
  method: string;
  funding: string;
  monthly: string;
  accumulated: string;
  book_value: string;
  status: string;
  status_label: string;
  disposed_on: string | null;
  sale_amount: string | null;
  supplier: string;
  notes: string;
  schedule?: { month: string; amount: string; posted: boolean }[];
}

const CATS = [
  { value: "machine", label: "Máquinas" },
  { value: "equipment", label: "Equipos de entrenamiento" },
  { value: "furniture", label: "Mobiliario" },
  { value: "computer", label: "Computadoras" },
  { value: "facilities", label: "Equipamiento de instalaciones / remodelación" },
];

export default function AssetsPage() {
  const { data: meta } = useMeta();
  const toast = useToast();
  const refresh = useRefresh();
  const [form, setForm] = useState(false);
  const [sel, setSel] = useState<number | null>(null);
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["finance", "assets"],
    queryFn: () => fin<{ rows: Asset[]; totals: { cost: string; accumulated: string; book_value: string }; missing_depreciation: number }>("/assets"),
  });
  const dep = useMutation({
    mutationFn: () => post<{ posted: number }>("/assets/depreciate"),
    onSuccess: (r) => { toast(r.posted ? `Se registraron ${r.posted} meses de depreciación` : "La depreciación ya está al día"); refresh(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  return (
    <div>
      <Header
        title="Activos y depreciación"
        sub="Comprar una máquina no es gasto del mes: se deprecia en línea recta durante su vida útil."
        right={
          <>
            <Button size="sm" variant="secondary" icon={Calculator} loading={dep.isPending} onClick={() => dep.mutate()}>Registrar depreciación</Button>
            <Button size="sm" icon={Plus} disabled={!meta} onClick={() => setForm(true)}>Nuevo activo</Button>
          </>
        }
      />
      {data && data.missing_depreciation > 0 && (
        <Notice>Faltan {data.missing_depreciation} mes(es) de depreciación por registrar (el cierre nocturno también lo hace solo).</Notice>
      )}
      {data && (
        <div className="mb-4 grid grid-cols-3 gap-2">
          {[["Valor de adquisición", data.totals.cost], ["Depreciación acumulada", data.totals.accumulated], ["Valor en libros", data.totals.book_value]].map(([k, v]) => (
            <Card key={k} className="p-3">
              <p className="t-label">{k}</p>
              <p className="mt-1 font-extrabold tabular-nums">{mxn(v)}</p>
            </Card>
          ))}
        </div>
      )}
      {isLoading ? <Spinner /> : error ? <ErrorBox error={error} onRetry={refetch} /> : !data?.rows.length ? (
        <Card><EmptyState icon={Building2} text="Registra máquinas, equipos, mobiliario y computadoras del gym." /></Card>
      ) : (
        <TableWrap>
          <thead className="border-b border-line">
            <tr>
              <th className={th}>Activo</th>
              <th className={cx(th, "text-right")}>Adquisición</th>
              <th className={cx(th, "text-right")}>Dep. mensual</th>
              <th className={cx(th, "text-right")}>Acumulada</th>
              <th className={cx(th, "text-right")}>En libros</th>
              <th className={th}>Estado</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {data.rows.map((a) => (
              <tr key={a.id} onClick={() => setSel(a.id)} className={cx("cursor-pointer hover:bg-surface-2", a.status === "cancelled" && "opacity-50")}>
                <td className={td}>
                  <p className="font-semibold">{a.name}</p>
                  <p className="text-xs text-ink-2">{a.category_label} · {dateTxt(a.acquired_on)} · {a.useful_life_months} meses</p>
                </td>
                <td className={cx(td, "text-right")}>{mxn(a.cost)}</td>
                <td className={cx(td, "text-right")}>{mxn(a.monthly)}</td>
                <td className={cx(td, "text-right")}>{mxn(a.accumulated)}</td>
                <td className={cx(td, "text-right font-bold")}>{mxn(a.book_value)}</td>
                <td className={td}><Pill status={a.status} label={a.status_label} /></td>
              </tr>
            ))}
          </tbody>
        </TableWrap>
      )}
      {meta && (
        <Sheet open={form} onClose={() => setForm(false)} title="Nuevo activo">
          {form && <AssetForm meta={meta} onDone={() => setForm(false)} />}
        </Sheet>
      )}
      {meta && <AssetDetail id={sel} meta={meta} onClose={() => setSel(null)} />}
    </div>
  );
}

function AssetForm({ meta, onDone }: { meta: Meta; onDone: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const today = useToday();
  const [key] = useState(newKey);
  const [f, setF] = useState({
    name: "", category: "machine", acquired_on: today, cost: "", residual_value: "0", useful_life_months: 60,
    funding: "cash", money_account_id: (meta.settings.transfer_account ?? "") as number | "", supplier: "", due_on: "", notes: "",
    attachment: null as { id: number; name: string } | null,
  });
  const save = useMutation({
    mutationFn: () => post("/assets", {
      ...f, attachment: undefined, attachment_id: f.attachment?.id ?? null, money_account_id: f.funding === "cash" ? f.money_account_id || null : null,
      due_on: f.funding === "credit" ? f.due_on || f.acquired_on : null, residual_value: f.residual_value || "0", idempotency_key: key,
    }),
    onSuccess: () => { toast("Activo registrado"); refresh(); onDone(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const monthly = validAmount(f.cost) && f.useful_life_months > 0 ? (Number(f.cost) - Number(f.residual_value || 0)) / f.useful_life_months : null;
  const ok = f.name.trim() && validAmount(f.cost) && Number(f.residual_value || 0) < Number(f.cost) && f.useful_life_months >= 1 && (f.funding !== "cash" || f.money_account_id);
  return (
    <div className="space-y-4">
      <Field label="Nombre del activo"><Input value={f.name} maxLength={120} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Ej. Caminadora Life Fitness" /></Field>
      <Field label="Tipo">
        <Select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>{CATS.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}</Select>
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Fecha de adquisición"><Input type="date" value={f.acquired_on} max={today} onChange={(e) => setF({ ...f, acquired_on: e.target.value })} /></Field>
        <Field label="Valor de adquisición"><MoneyInput value={f.cost} onChange={(v) => setF({ ...f, cost: v })} /></Field>
        <Field label="Valor residual"><MoneyInput value={f.residual_value} onChange={(v) => setF({ ...f, residual_value: v })} /></Field>
        <Field label="Vida útil (meses)" hint="Ej. 60 = 5 años">
          <Input inputMode="numeric" value={f.useful_life_months} onChange={(e) => setF({ ...f, useful_life_months: Number(e.target.value.replace(/\D/g, "")) || 0 })} />
        </Field>
      </div>
      {monthly !== null && <p className="text-sm text-ink-2">Método: línea recta · depreciación mensual estimada: <b className="text-ink">{mxn(monthly.toFixed(2))}</b> (desde el mes siguiente).</p>}
      <Field label="¿Cómo se pagó?">
        <Select value={f.funding} onChange={(e) => setF({ ...f, funding: e.target.value })}>
          <option value="cash">Pagado de caja o banco</option>
          <option value="credit">A crédito (queda en cuentas por pagar)</option>
          <option value="existing">Ya era del gym (saldo inicial, sin movimiento de dinero)</option>
        </Select>
      </Field>
      {f.funding === "cash" && <Field label="Cuenta de origen"><AccountSelect meta={meta} value={f.money_account_id} onChange={(v) => setF({ ...f, money_account_id: v })} /></Field>}
      {f.funding === "credit" && <Field label="Fecha de vencimiento del pago"><Input type="date" value={f.due_on} onChange={(e) => setF({ ...f, due_on: e.target.value })} /></Field>}
      <Field label="Proveedor"><Input value={f.supplier} onChange={(e) => setF({ ...f, supplier: e.target.value })} /></Field>
      <Field label="Notas"><TextArea value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
      <AttachmentField value={f.attachment} onChange={(a) => setF({ ...f, attachment: a })} />
      <Button full loading={save.isPending} disabled={!ok} onClick={() => save.mutate()}>Guardar</Button>
    </div>
  );
}

function AssetDetail({ id, meta, onClose }: { id: number | null; meta: Meta; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const today = useToday();
  const [dispose, setDispose] = useState<{ date: string; sale_amount: string; money_account_id: number | ""; reason: string } | null>(null);
  const [cancel, setCancel] = useState(false);
  const { data: a } = useQuery({ enabled: id !== null, queryKey: ["finance", "asset", id], queryFn: () => fin<Asset>(`/assets/${id}`) });
  const doDispose = useMutation({
    mutationFn: () => post(`/assets/${id}/dispose`, { ...dispose, sale_amount: dispose!.sale_amount || "0", money_account_id: dispose!.money_account_id || null }),
    onSuccess: () => { toast("Baja registrada"); refresh(); setDispose(null); onClose(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const doCancel = useMutation({
    mutationFn: (reason: string) => post(`/assets/${id}/cancel`, { reason }),
    onSuccess: () => { toast("Activo cancelado"); refresh(); setCancel(false); onClose(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  return (
    <>
      <Sheet open={id !== null && !cancel} onClose={() => { setDispose(null); onClose(); }} title={a?.name ?? "Activo"}>
        {!a ? <Spinner /> : dispose ? (
          <div className="space-y-4">
            <p className="text-sm text-ink-2">Valor en libros actual: <b className="text-ink">{mxn(a.book_value)}</b>. La diferencia con el precio de venta se registra como utilidad o pérdida.</p>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Fecha de baja"><Input type="date" value={dispose.date} max={today} onChange={(e) => setDispose({ ...dispose, date: e.target.value })} /></Field>
              <Field label="Precio de venta (0 si se desecha)"><MoneyInput value={dispose.sale_amount} onChange={(v) => setDispose({ ...dispose, sale_amount: v })} /></Field>
            </div>
            {Number(dispose.sale_amount) > 0 && <Field label="Cuenta de destino"><AccountSelect meta={meta} value={dispose.money_account_id} onChange={(v) => setDispose({ ...dispose, money_account_id: v })} /></Field>}
            <Field label="Motivo"><TextArea value={dispose.reason} onChange={(e) => setDispose({ ...dispose, reason: e.target.value })} /></Field>
            <Button full loading={doDispose.isPending} disabled={dispose.reason.trim().length < 3 || (Number(dispose.sale_amount) > 0 && !dispose.money_account_id)} onClick={() => doDispose.mutate()}>Registrar baja</Button>
          </div>
        ) : (
          <div className="space-y-4">
            <dl className="divide-y divide-line text-sm">
              {([
                ["Tipo", a.category_label], ["Adquisición", `${dateTxt(a.acquired_on)} · ${mxn(a.cost)}`], ["Valor residual", mxn(a.residual_value)],
                ["Vida útil", `${a.useful_life_months} meses`], ["Método", a.method], ["Depreciación mensual", mxn(a.monthly)],
                ["Depreciación acumulada", mxn(a.accumulated)], ["Valor en libros", mxn(a.book_value)], ["Estado", a.status_label],
                ...(a.disposed_on ? [["Baja", `${dateTxt(a.disposed_on)} · venta ${mxn(a.sale_amount)}`]] : []),
              ] as [string, string][]).map(([k, v]) => (
                <div key={k} className="flex justify-between gap-4 py-2"><dt className="text-ink-2">{k}</dt><dd className="text-right font-medium">{v}</dd></div>
              ))}
            </dl>
            {a.schedule && (
              <details className="rounded-btn border border-line p-3 text-sm">
                <summary className="cursor-pointer font-semibold">Tabla de depreciación ({a.schedule.length} meses)</summary>
                <ul className="mt-2 max-h-60 divide-y divide-line overflow-y-auto">
                  {a.schedule.map((s) => (
                    <li key={s.month} className="flex justify-between py-1.5">
                      <span className="capitalize">{new Date(`${s.month}T12:00:00`).toLocaleDateString("es-MX", { month: "long", year: "numeric" })}</span>
                      <span className="tabular-nums">{mxn(s.amount)} {s.posted ? <span className="text-success">✓</span> : <span className="text-ink-2">·</span>}</span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
            {a.status === "active" && (
              <div className="flex gap-2">
                <Button variant="secondary" full onClick={() => setDispose({ date: today, sale_amount: "", money_account_id: meta.settings.transfer_account ?? "", reason: "" })}>Vender / dar de baja</Button>
                <Button variant="danger" full icon={Ban} onClick={() => setCancel(true)}>Cancelar registro</Button>
              </div>
            )}
          </div>
        )}
      </Sheet>
      <ReasonSheet open={cancel} title="Cancelar activo (error de captura)" onClose={() => setCancel(false)} busy={doCancel.isPending} onConfirm={(r) => doCancel.mutate(r)} />
    </>
  );
}
