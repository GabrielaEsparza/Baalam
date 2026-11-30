import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeftRight, Ban, ClipboardCheck, Landmark, Pencil, Plus, Wallet } from "lucide-react";
import { Button, Card, EmptyState, Field, Input, Sheet, Spinner, Switch, Tabs, cx } from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { fin, newKey, post, put, type Meta, type MoneyAccount } from "./api";
import {
  AccountSelect, Header, MoneyInput, PeriodFilter, Pill, ReasonSheet, Select, TableWrap, TextArea, dateTxt, mxn, td, th,
  useMeta, usePeriod, useRefresh, useToday, validAmount,
} from "./ui";

const KINDS = [
  { value: "transfer", label: "Transferencia entre cuentas propias" },
  { value: "opening", label: "Saldo inicial" },
  { value: "adjustment_in", label: "Ajuste: sobrante" },
  { value: "adjustment_out", label: "Ajuste: faltante" },
  { value: "loan_in", label: "Préstamo recibido" },
  { value: "loan_payment", label: "Pago de capital de préstamo" },
  { value: "contribution", label: "Aportación de socios" },
  { value: "withdrawal", label: "Retiro del propietario" },
  { value: "distribution", label: "Distribución de utilidades" },
];

interface Movement { id: number; kind: string; kind_label: string; date: string; amount: string; account: string; to_account: string | null; description: string; reference: string; status: string; cancel_reason: string }
interface Check { id: number; kind: string; kind_label: string; account: string; date: string; book_balance: string; actual_balance: string; difference: string; notes: string; adjusted: boolean }

type Tab = "accounts" | "movements" | "checks";

export default function CashPage() {
  const { data: meta, isLoading } = useMeta();
  const [tab, setTab] = useState<Tab>("accounts");
  const [newAcc, setNewAcc] = useState(false);
  const [mov, setMov] = useState(false);
  const [check, setCheck] = useState(false);
  const total = meta?.accounts.filter((a) => a.active).reduce((s, a) => s + Number(a.balance), 0) ?? 0;
  return (
    <div>
      <Header
        title="Caja y bancos"
        sub="Cada movimiento está ligado a su operación de origen (cobro, pago, transferencia…)."
        right={
          <>
            <Button size="sm" variant="secondary" icon={ClipboardCheck} disabled={!meta} onClick={() => setCheck(true)}>Corte / conciliación</Button>
            <Button size="sm" variant="secondary" icon={ArrowLeftRight} disabled={!meta} onClick={() => setMov(true)}>Movimiento</Button>
            <Button size="sm" icon={Plus} onClick={() => setNewAcc(true)}>Nueva cuenta</Button>
          </>
        }
      />
      <Card className="mb-4 flex items-center justify-between p-3">
        <span className="t-label">Saldo disponible total</span>
        <b className="text-xl tabular-nums">{mxn(total)}</b>
      </Card>
      <Tabs<Tab> className="mb-4" value={tab} onChange={setTab} options={[{ value: "accounts", label: "Cuentas" }, { value: "movements", label: "Movimientos" }, { value: "checks", label: "Cortes" }]} />
      {isLoading || !meta ? <Spinner /> : tab === "accounts" ? <Accounts meta={meta} /> : tab === "movements" ? <Movements /> : <Checks />}
      <NewAccountSheet open={newAcc} onClose={() => setNewAcc(false)} />
      {meta && <MovementSheet open={mov} meta={meta} onClose={() => setMov(false)} />}
      {meta && <CheckSheet open={check} meta={meta} onClose={() => setCheck(false)} />}
    </div>
  );
}

function Accounts({ meta }: { meta: Meta }) {
  const [sel, setSel] = useState<MoneyAccount | null>(null);
  const [edit, setEdit] = useState<MoneyAccount | null>(null);
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2">
        {meta.accounts.map((a) => (
          <Card key={a.id} className={cx("flex items-center gap-3", !a.active && "opacity-50")}>
            <div className="grid size-11 shrink-0 place-items-center rounded-full bg-surface-2 text-orchid">
              {a.kind === "cash" ? <Wallet className="size-5" /> : <Landmark className="size-5" />}
            </div>
            <button onClick={() => setSel(a)} className="min-w-0 flex-1 text-left">
              <p className="truncate font-semibold">{a.name}</p>
              <p className="text-xs text-ink-2">{a.kind_label}{!a.active && " · desactivada"}</p>
              <p className={cx("text-lg font-extrabold tabular-nums", Number(a.balance) < 0 && "text-danger")}>{mxn(a.balance)}</p>
            </button>
            <button aria-label={`Editar ${a.name}`} onClick={() => setEdit(a)} className="grid size-9 place-items-center rounded-full hover:bg-surface-2"><Pencil className="size-4" /></button>
          </Card>
        ))}
      </div>
      <AccountLedger account={sel} onClose={() => setSel(null)} />
      <EditAccountSheet account={edit} onClose={() => setEdit(null)} />
    </>
  );
}

function AccountLedger({ account, onClose }: { account: MoneyAccount | null; onClose: () => void }) {
  const [p] = usePeriod();
  const { data, isLoading } = useQuery({
    enabled: !!account,
    queryKey: ["finance", "ledger", account?.id, p.start, p.end],
    queryFn: () => fin<{ opening: string; closing: string; rows: { date: string; memo: string; source_label: string; inflow: string; outflow: string; balance: string; entry_id: number }[] }>(`/accounts/${account!.id}/ledger`, { query: { start: p.start, end: p.end } }),
  });
  return (
    <Sheet open={!!account} onClose={onClose} title={account?.name ?? ""}>
      <PeriodFilter />
      {isLoading || !data ? <Spinner /> : (
        <div className="space-y-2 text-sm">
          <div className="flex justify-between"><span className="text-ink-2">Saldo inicial</span><b className="tabular-nums">{mxn(data.opening)}</b></div>
          {data.rows.length === 0 ? <p className="py-6 text-center text-ink-2">Sin movimientos en el periodo.</p> : (
            <ul className="divide-y divide-line rounded-btn border border-line">
              {data.rows.map((r) => (
                <li key={`${r.entry_id}-${r.balance}`} className="flex gap-2 px-3 py-2">
                  <div className="min-w-0 flex-1">
                    <p className="truncate">{r.memo}</p>
                    <p className="text-xs text-ink-2">{dateTxt(r.date)} · {r.source_label} · póliza #{r.entry_id}</p>
                  </div>
                  <div className="text-right tabular-nums">
                    <p className={Number(r.inflow) ? "font-semibold text-success" : "font-semibold"}>{Number(r.inflow) ? `+${mxn(r.inflow)}` : `−${mxn(r.outflow)}`}</p>
                    <p className="text-xs text-ink-2">{mxn(r.balance)}</p>
                  </div>
                </li>
              ))}
            </ul>
          )}
          <div className="flex justify-between"><span className="text-ink-2">Saldo final</span><b className="tabular-nums">{mxn(data.closing)}</b></div>
        </div>
      )}
    </Sheet>
  );
}

function NewAccountSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const today = useToday();
  const [f, setF] = useState({ name: "", kind: "bank", notes: "", opening_balance: "", opening_date: today });
  const save = useMutation({
    mutationFn: () => post("/accounts", { ...f, opening_balance: f.opening_balance || null }),
    onSuccess: () => { toast("Cuenta creada"); refresh(); onClose(); setF({ name: "", kind: "bank", notes: "", opening_balance: "", opening_date: today }); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  return (
    <Sheet open={open} onClose={onClose} title="Nueva caja o cuenta">
      <div className="space-y-4">
        <Field label="Nombre"><Input value={f.name} maxLength={80} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Ej. BBVA empresarial" /></Field>
        <Field label="Tipo">
          <Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>
            <option value="cash">Caja de efectivo</option>
            <option value="bank">Cuenta bancaria</option>
            <option value="terminal">Terminal bancaria</option>
            <option value="other">Otra</option>
          </Select>
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Saldo inicial (opcional)"><MoneyInput value={f.opening_balance} onChange={(v) => setF({ ...f, opening_balance: v })} /></Field>
          <Field label="Fecha del saldo inicial"><Input type="date" value={f.opening_date} max={today} onChange={(e) => setF({ ...f, opening_date: e.target.value })} /></Field>
        </div>
        <Field label="Notas"><Input value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
        <Button full loading={save.isPending} disabled={!f.name.trim()} onClick={() => save.mutate()}>Crear</Button>
      </div>
    </Sheet>
  );
}

function EditAccountSheet({ account, onClose }: { account: MoneyAccount | null; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const [f, setF] = useState<{ name: string; notes: string; active: boolean } | null>(null);
  const cur = f ?? (account ? { name: account.name, notes: account.notes, active: account.active } : null);
  const save = useMutation({
    mutationFn: () => put(`/accounts/${account!.id}`, cur),
    onSuccess: () => { toast("Cuenta actualizada"); refresh(); setF(null); onClose(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  return (
    <Sheet open={!!account} onClose={() => { setF(null); onClose(); }} title="Editar cuenta">
      {cur && (
        <div className="space-y-4">
          <Field label="Nombre"><Input value={cur.name} onChange={(e) => setF({ ...cur, name: e.target.value })} /></Field>
          <Field label="Notas"><Input value={cur.notes} onChange={(e) => setF({ ...cur, notes: e.target.value })} /></Field>
          <Switch label="Activa (para desactivar, el saldo debe ser 0)" checked={cur.active} onChange={(v) => setF({ ...cur, active: v })} />
          <Button full loading={save.isPending} disabled={!cur.name.trim()} onClick={() => save.mutate()}>Guardar</Button>
        </div>
      )}
    </Sheet>
  );
}

function MovementSheet({ open, meta, onClose }: { open: boolean; meta: Meta; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const today = useToday();
  const [key, setKey] = useState(newKey);
  const blank = { kind: "transfer", date: today, amount: "", account_id: "" as number | "", to_account_id: "" as number | "", description: "", reference: "" };
  const [f, setF] = useState(blank);
  const needsReason = f.kind.startsWith("adjustment");
  const save = useMutation({
    mutationFn: () => post("/cash/movements", { ...f, to_account_id: f.kind === "transfer" ? f.to_account_id : null, idempotency_key: key }),
    onSuccess: () => { toast("Movimiento registrado"); refresh(); setF(blank); setKey(newKey()); onClose(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const ok = validAmount(f.amount) && f.account_id && (f.kind !== "transfer" || (f.to_account_id && f.to_account_id !== f.account_id)) && (!needsReason || f.description.trim());
  return (
    <Sheet open={open} onClose={onClose} title="Movimiento de caja o banco">
      <div className="space-y-4">
        <Field label="Tipo">
          <Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>
            {KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </Select>
        </Field>
        <p className="text-xs text-ink-2">
          {f.kind === "transfer" && "No cuenta como ingreso ni gasto: solo cambia el dinero de cuenta."}
          {["loan_in", "loan_payment", "contribution", "withdrawal", "distribution"].includes(f.kind) && "Actividad de financiamiento: no afecta el estado de resultados."}
          {needsReason && "Los ajustes requieren justificación y quedan en la bitácora."}
          {f.kind === "opening" && "El saldo con el que la cuenta inicia en el sistema."}
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Importe"><MoneyInput value={f.amount} onChange={(v) => setF({ ...f, amount: v })} /></Field>
          <Field label="Fecha"><Input type="date" value={f.date} max={today} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
          <Field label={f.kind === "transfer" ? "Desde" : "Cuenta"}><AccountSelect meta={meta} value={f.account_id} onChange={(v) => setF({ ...f, account_id: v })} /></Field>
          {f.kind === "transfer" && <Field label="Hacia"><AccountSelect meta={meta} value={f.to_account_id} onChange={(v) => setF({ ...f, to_account_id: v })} /></Field>}
        </div>
        <Field label={needsReason ? "Justificación" : "Descripción"}><TextArea value={f.description} maxLength={200} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
        <Field label="Referencia"><Input value={f.reference} maxLength={80} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
        <Button full loading={save.isPending} disabled={!ok} onClick={() => save.mutate()}>Registrar</Button>
      </div>
    </Sheet>
  );
}

function Movements() {
  const [p] = usePeriod();
  const toast = useToast();
  const refresh = useRefresh();
  const [cancel, setCancel] = useState<number | null>(null);
  const { data, isLoading } = useQuery({ queryKey: ["finance", "movements", p.start, p.end], queryFn: () => fin<Movement[]>("/cash/movements", { query: { start: p.start, end: p.end } }) });
  const doCancel = useMutation({
    mutationFn: (reason: string) => post(`/cash/movements/${cancel}/cancel`, { reason }),
    onSuccess: () => { toast("Movimiento cancelado"); refresh(); setCancel(null); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  return (
    <>
      <PeriodFilter />
      {isLoading ? <Spinner /> : !data?.length ? (
        <Card><EmptyState icon={ArrowLeftRight} text="Sin transferencias, ajustes ni movimientos de capital en el periodo. Los cobros y pagos se ven al abrir cada cuenta." /></Card>
      ) : (
        <Card className="divide-y divide-line p-0">
          {data.map((m) => (
            <div key={m.id} className={cx("flex items-center gap-3 px-4 py-3", m.status === "cancelled" && "opacity-50")}>
              <div className="min-w-0 flex-1">
                <p className="truncate font-semibold">{m.kind_label}</p>
                <p className="truncate text-xs text-ink-2">{dateTxt(m.date)} · {m.account}{m.to_account && ` → ${m.to_account}`}{m.description && ` · ${m.description}`}</p>
                {m.status === "cancelled" && <p className="text-xs">Cancelado: {m.cancel_reason}</p>}
              </div>
              <b className="tabular-nums">{mxn(m.amount)}</b>
              {m.status === "active" && <button aria-label="Cancelar movimiento" onClick={() => setCancel(m.id)} className="grid size-9 place-items-center rounded-full text-danger hover:bg-surface-2"><Ban className="size-4" /></button>}
            </div>
          ))}
        </Card>
      )}
      <ReasonSheet open={cancel !== null} title="Cancelar movimiento" onClose={() => setCancel(null)} busy={doCancel.isPending} onConfirm={(r) => doCancel.mutate(r)} />
    </>
  );
}

function CheckSheet({ open, meta, onClose }: { open: boolean; meta: Meta; onClose: () => void }) {
  const toast = useToast();
  const refresh = useRefresh();
  const today = useToday();
  const [f, setF] = useState({ kind: "count", account_id: "" as number | "", date: today, actual_balance: "", notes: "", adjust: false });
  const acc = meta.accounts.find((a) => a.id === f.account_id);
  const save = useMutation({
    mutationFn: () => post<{ book_balance: string; difference: string }>("/cash/checks", f),
    onSuccess: (r) => {
      toast(Number(r.difference) === 0 ? "Cuadra: sin diferencias" : `Diferencia de ${mxn(r.difference)}${f.adjust ? " (ajustada)" : ""}`, Number(r.difference) === 0 ? "ok" : "error");
      refresh();
      onClose();
    },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const diff = acc && f.actual_balance !== "" && f.date === today ? Number(f.actual_balance) - Number(acc.balance) : null;
  return (
    <Sheet open={open} onClose={onClose} title="Corte de caja / conciliación">
      <div className="space-y-4">
        <Tabs value={f.kind} onChange={(v) => setF({ ...f, kind: v })} options={[{ value: "count", label: "Corte de caja" }, { value: "reconciliation", label: "Conciliación bancaria" }]} />
        <p className="text-sm text-ink-2">{f.kind === "count" ? "Cuenta el efectivo físico y compáralo con el sistema." : "Compara el saldo del estado de cuenta con el sistema."}</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Cuenta"><AccountSelect meta={meta} value={f.account_id} onChange={(v) => setF({ ...f, account_id: v })} /></Field>
          <Field label="Fecha"><Input type="date" value={f.date} max={today} onChange={(e) => setF({ ...f, date: e.target.value })} /></Field>
        </div>
        <Field label={f.kind === "count" ? "Efectivo contado" : "Saldo del estado de cuenta"}>
          <MoneyInput value={f.actual_balance} onChange={(v) => setF({ ...f, actual_balance: v })} />
        </Field>
        {diff !== null && (
          <p className={cx("text-sm font-semibold", Math.abs(diff) < 0.005 ? "text-success" : "text-danger")}>
            Sistema: {mxn(acc!.balance)} · Diferencia: {mxn(diff)}
          </p>
        )}
        <Field label="Observaciones / justificación"><TextArea value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
        <Switch label="Registrar ajuste por la diferencia" checked={f.adjust} onChange={(v) => setF({ ...f, adjust: v })} />
        <Button full loading={save.isPending} disabled={!f.account_id || f.actual_balance === "" || (f.adjust && !f.notes.trim())} onClick={() => save.mutate()}>Guardar</Button>
      </div>
    </Sheet>
  );
}

function Checks() {
  const { data, isLoading } = useQuery({ queryKey: ["finance", "checks"], queryFn: () => fin<Check[]>("/cash/checks") });
  if (isLoading) return <Spinner />;
  if (!data?.length) return <Card><EmptyState icon={ClipboardCheck} text="Aún no hay cortes de caja ni conciliaciones." /></Card>;
  return (
    <TableWrap>
      <thead className="border-b border-line">
        <tr>
          <th className={th}>Fecha / cuenta</th>
          <th className={cx(th, "text-right")}>Sistema</th>
          <th className={cx(th, "text-right")}>Real</th>
          <th className={cx(th, "text-right")}>Diferencia</th>
          <th className={th}>Estado</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-line">
        {data.map((c) => (
          <tr key={c.id}>
            <td className={td}>
              <p className="font-semibold">{c.kind_label} · {c.account}</p>
              <p className="text-xs text-ink-2">{dateTxt(c.date)}{c.notes && ` · ${c.notes}`}</p>
            </td>
            <td className={cx(td, "text-right")}>{mxn(c.book_balance)}</td>
            <td className={cx(td, "text-right")}>{mxn(c.actual_balance)}</td>
            <td className={cx(td, "text-right font-bold", Number(c.difference) !== 0 && "text-danger")}>{mxn(c.difference)}</td>
            <td className={td}>
              {Number(c.difference) === 0 ? <Pill status="paid" label="Cuadra" /> : c.adjusted ? <Pill status="partial" label="Ajustado" /> : <Pill status="overdue" label="Con diferencia" />}
            </td>
          </tr>
        ))}
      </tbody>
    </TableWrap>
  );
}
