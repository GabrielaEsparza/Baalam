import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Lock, LockOpen, ShieldCheck } from "lucide-react";
import { Button, Card, Field, Input, Spinner, cx } from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { fin, post, put } from "./api";
import { AccountSelect, Header, MoneyInput, Pill, ReasonSheet, SectionLabel, useMeta, useRefresh } from "./ui";

interface PeriodRow { year: number; month: number; label: string; closed: boolean; closed_at: string | null; notes: string; can_close: boolean }
interface AuditRow { id: number; at: string; user: string; action: string; model: string; summary: string; ip: string | null }

export default function FinanceSettingsPage() {
  return (
    <div className="space-y-6">
      <Header title="Cierres y ajustes" sub="Cierre de periodos, cuentas por defecto y bitácora de auditoría." />
      <Periods />
      <Defaults />
      <Audit />
    </div>
  );
}

function Periods() {
  const toast = useToast();
  const refresh = useRefresh();
  const [reopen, setReopen] = useState<PeriodRow | null>(null);
  const { data, isLoading } = useQuery({ queryKey: ["finance", "periods"], queryFn: () => fin<PeriodRow[]>("/periods") });
  const close = useMutation({
    mutationFn: (p: PeriodRow) => post("/periods/close", { year: p.year, month: p.month }),
    onSuccess: () => { toast("Periodo cerrado"); refresh(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  const doReopen = useMutation({
    mutationFn: (reason: string) => post("/periods/reopen", { year: reopen!.year, month: reopen!.month, reason }),
    onSuccess: () => { toast("Periodo reabierto"); refresh(); setReopen(null); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  return (
    <section>
      <SectionLabel>Cierre de periodos</SectionLabel>
      <p className="mb-2 text-sm text-ink-2">
        Al cerrar un mes se generan sus gastos recurrentes y su depreciación, y ya no acepta movimientos. Las correcciones posteriores
        se registran como reversiones en el primer periodo abierto.
      </p>
      {isLoading ? <Spinner /> : (
        <Card className="divide-y divide-line p-0">
          {data?.map((p) => (
            <div key={`${p.year}-${p.month}`} className="flex items-center gap-3 px-4 py-2.5">
              <div className="min-w-0 flex-1">
                <p className="font-medium capitalize">{p.label}</p>
                {p.notes && <p className="truncate text-xs text-ink-2">{p.notes}</p>}
              </div>
              {p.closed ? <Pill status="paid" label="Cerrado" /> : <Pill status="pending" label={p.can_close ? "Abierto" : "En curso"} />}
              {p.closed ? (
                <Button size="sm" variant="ghost" icon={LockOpen} onClick={() => setReopen(p)}>Reabrir</Button>
              ) : (
                <Button size="sm" variant="secondary" icon={Lock} disabled={!p.can_close} loading={close.isPending && close.variables === p}
                  onClick={() => confirm(`¿Cerrar ${p.label}? Ya no se podrán registrar movimientos con fecha de ese mes.`) && close.mutate(p)}>
                  Cerrar
                </Button>
              )}
            </div>
          ))}
        </Card>
      )}
      <ReasonSheet open={!!reopen} title={`Reabrir ${reopen?.label ?? ""}`} onClose={() => setReopen(null)} busy={doReopen.isPending}
        hint="Reabrir permite volver a registrar en ese mes. Queda en la bitácora." onConfirm={(r) => doReopen.mutate(r)} />
    </section>
  );
}

function Defaults() {
  const { data: meta } = useMeta();
  const toast = useToast();
  const refresh = useRefresh();
  const [f, setF] = useState<{ cash_account: number | ""; transfer_account: number | ""; card_account: number | ""; other_account: number | ""; variable_cost_per_member: string; receivable_days: string } | null>(null);
  useEffect(() => {
    if (meta && !f) {
      const s = meta.settings;
      setF({
        cash_account: s.cash_account ?? "", transfer_account: s.transfer_account ?? "", card_account: s.card_account ?? "", other_account: s.other_account ?? "",
        variable_cost_per_member: s.variable_cost_per_member ?? "", receivable_days: String(s.receivable_days),
      });
    }
  }, [meta, f]);
  const save = useMutation({
    mutationFn: () => put("/settings", {
      cash_account: f!.cash_account || null, transfer_account: f!.transfer_account || null, card_account: f!.card_account || null,
      other_account: f!.other_account || null, variable_cost_per_member: f!.variable_cost_per_member === "" ? null : f!.variable_cost_per_member,
      receivable_days: Number(f!.receivable_days || 0),
    }),
    onSuccess: () => { toast("Ajustes guardados"); refresh(); },
    onError: (e) => toast((e as Error).message, "error"),
  });
  if (!meta || !f) return <Spinner />;
  return (
    <section>
      <SectionLabel>Cuentas por defecto</SectionLabel>
      <p className="mb-2 text-sm text-ink-2">A qué caja o banco llegan los pagos de membresía según el método con que se registran en la ficha del miembro.</p>
      <Card className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Efectivo"><AccountSelect meta={meta} value={f.cash_account} onChange={(v) => setF({ ...f, cash_account: v })} /></Field>
          <Field label="Transferencia"><AccountSelect meta={meta} value={f.transfer_account} onChange={(v) => setF({ ...f, transfer_account: v })} /></Field>
          <Field label="Tarjeta"><AccountSelect meta={meta} value={f.card_account} onChange={(v) => setF({ ...f, card_account: v })} /></Field>
          <Field label="Otro"><AccountSelect meta={meta} value={f.other_account} onChange={(v) => setF({ ...f, other_account: v })} /></Field>
          <Field label="Costo variable por miembro (opcional)" hint="Vacío = se estima con los gastos variables reales.">
            <MoneyInput value={f.variable_cost_per_member} onChange={(v) => setF({ ...f, variable_cost_per_member: v })} />
          </Field>
          <Field label="Plazo de cobro por defecto (días)">
            <Input inputMode="numeric" value={f.receivable_days} onChange={(e) => setF({ ...f, receivable_days: e.target.value.replace(/\D/g, "").slice(0, 3) })} />
          </Field>
        </div>
        <Button loading={save.isPending} onClick={() => save.mutate()}>Guardar ajustes</Button>
      </Card>
    </section>
  );
}

const ACTIONS: Record<string, string> = { create: "Alta", update: "Edición", cancel: "Cancelación", close: "Cierre", reopen: "Reapertura", dispose: "Baja", export: "Exportación", sync: "Importación", delete: "Eliminación" };

function Audit() {
  const [limit, setLimit] = useState(50);
  const { data, isLoading } = useQuery({ queryKey: ["finance", "audit", limit], queryFn: () => fin<AuditRow[]>("/audit", { query: { limit } }) });
  return (
    <section>
      <SectionLabel>Bitácora de auditoría</SectionLabel>
      <p className="mb-2 flex gap-2 text-sm text-ink-2"><ShieldCheck className="size-4 shrink-0" /> Cada alta, edición, cancelación, cierre y exportación queda registrada.</p>
      {isLoading ? <Spinner /> : (
        <Card className="divide-y divide-line p-0">
          {data?.length === 0 && <p className="p-4 text-sm text-ink-2">Sin movimientos todavía.</p>}
          {data?.map((a) => (
            <div key={a.id} className="px-4 py-2.5 text-sm">
              <p><b className={cx(a.action === "cancel" && "text-danger")}>{ACTIONS[a.action] ?? a.action}</b> · {a.summary}</p>
              <p className="text-xs text-ink-2">
                {new Date(a.at).toLocaleString("es-MX", { dateStyle: "medium", timeStyle: "short" })} · {a.user}{a.ip && ` · ${a.ip}`}
              </p>
            </div>
          ))}
        </Card>
      )}
      {data && data.length >= limit && limit < 500 && (
        <div className="mt-2 text-center"><Button size="sm" variant="ghost" onClick={() => setLimit(limit + 100)}>Ver más</Button></div>
      )}
    </section>
  );
}
