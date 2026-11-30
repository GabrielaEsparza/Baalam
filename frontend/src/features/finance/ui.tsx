import { createContext, useContext, useMemo, useState, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, FileSpreadsheet, FileText, Paperclip, TrendingDown, TrendingUp, Upload, X } from "lucide-react";
import { Button, Card, Field, Input, Sheet, Tabs, cx } from "@/components/ui";
import { useToast } from "@/components/ui/toast";
import { isoDate } from "@/lib/format";
import { attachmentUrl, download, fin, uploadAttachment, type Meta, type Query } from "./api";

/* ---------------- Formato ---------------- */
export const mxn = (v: number | string | null | undefined) =>
  v === null || v === undefined || v === ""
    ? "—"
    : Number(v).toLocaleString("es-MX", { style: "currency", currency: "MXN", minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const mxnShort = (v: number) =>
  Math.abs(v) >= 1_000_000 ? `$${(v / 1_000_000).toFixed(1)}M` : Math.abs(v) >= 1000 ? `$${Math.round(v / 1000)}k` : `$${Math.round(v)}`;

export const pctTxt = (v: number | null | undefined, signed = false) =>
  v === null || v === undefined ? "—" : `${signed && v > 0 ? "+" : ""}${v.toLocaleString("es-MX", { maximumFractionDigits: 1 })}%`;

export const dateTxt = (d: string | null | undefined) =>
  d ? new Date(`${d.slice(0, 10)}T12:00:00`).toLocaleDateString("es-MX", { day: "numeric", month: "short", year: "numeric" }) : "—";

export const METHODS = [
  { value: "cash", label: "Efectivo" },
  { value: "transfer", label: "Transferencia" },
  { value: "card", label: "Tarjeta" },
  { value: "other", label: "Otro" },
];
export const methodTxt = (m: string) => METHODS.find((x) => x.value === m)?.label ?? "—";

/** Un monto válido con máximo 2 decimales. */
export const validAmount = (s: string) => /^\d+(\.\d{1,2})?$/.test(s.trim()) && Number(s) > 0;
export const cleanAmount = (s: string) => s.replace(/[^\d.]/g, "").replace(/(\..*)\./g, "$1");

/* ---------------- Periodo (compartido entre pantallas de Finanzas) ---------------- */
export type PeriodMode = "month" | "quarter" | "year" | "custom";
export interface Period {
  mode: PeriodMode;
  start: string;
  end: string;
}

const lastDay = (y: number, m: number) => new Date(y, m, 0).getDate();
export function monthRange(y: number, m: number): [string, string] {
  return [`${y}-${String(m).padStart(2, "0")}-01`, `${y}-${String(m).padStart(2, "0")}-${lastDay(y, m)}`];
}
export function periodFor(mode: PeriodMode, ref = new Date()): Period {
  const y = ref.getFullYear();
  const m = ref.getMonth() + 1;
  if (mode === "quarter") {
    const q0 = Math.floor((m - 1) / 3) * 3 + 1;
    return { mode, start: monthRange(y, q0)[0], end: monthRange(y, q0 + 2)[1] };
  }
  if (mode === "year") return { mode, start: `${y}-01-01`, end: `${y}-12-31` };
  const [start, end] = monthRange(y, m);
  return { mode, start, end };
}

const PeriodCtx = createContext<[Period, (p: Period) => void]>([periodFor("month"), () => {}]);

export function PeriodProvider({ children }: { children: ReactNode }) {
  const [p, setP] = useState<Period>(() => {
    try {
      const saved = sessionStorage.getItem("baalam-fin-period");
      if (saved) return JSON.parse(saved) as Period;
    } catch {
      /* sin almacenamiento */
    }
    return periodFor("month");
  });
  const set = (v: Period) => {
    setP(v);
    try {
      sessionStorage.setItem("baalam-fin-period", JSON.stringify(v));
    } catch {
      /* sin almacenamiento */
    }
  };
  return <PeriodCtx.Provider value={[p, set]}>{children}</PeriodCtx.Provider>;
}
export const usePeriod = () => useContext(PeriodCtx);

export function periodLabel(p: Period) {
  const s = new Date(`${p.start}T12:00:00`);
  if (p.mode === "month") return s.toLocaleDateString("es-MX", { month: "long", year: "numeric" });
  if (p.mode === "quarter") return `T${Math.floor(s.getMonth() / 3) + 1} ${s.getFullYear()}`;
  if (p.mode === "year") return String(s.getFullYear());
  return `${dateTxt(p.start)} – ${dateTxt(p.end)}`;
}

export function PeriodFilter() {
  const [p, setP] = usePeriod();
  const s = new Date(`${p.start}T12:00:00`);
  const y = s.getFullYear();
  const years = Array.from({ length: 7 }, (_, i) => new Date().getFullYear() + 1 - i);
  return (
    <Card className="mb-4 space-y-3 p-3">
      <Tabs<PeriodMode>
        value={p.mode}
        onChange={(m) => setP(m === "custom" ? { ...p, mode: m } : periodFor(m, s))}
        options={[
          { value: "month", label: "Mes" },
          { value: "quarter", label: "Trimestre" },
          { value: "year", label: "Año" },
          { value: "custom", label: "Rango" },
        ]}
      />
      <div className="flex flex-wrap items-end gap-2">
        {p.mode === "month" && (
          <Input
            type="month"
            aria-label="Mes"
            value={p.start.slice(0, 7)}
            onChange={(e) => {
              if (!e.target.value) return;
              const [yy, mm] = e.target.value.split("-").map(Number);
              const [a, b] = monthRange(yy, mm);
              setP({ mode: "month", start: a, end: b });
            }}
            className="max-w-[220px]"
          />
        )}
        {p.mode === "quarter" && (
          <>
            <Select aria-label="Trimestre" value={Math.floor(s.getMonth() / 3) + 1} className="max-w-[140px]"
              onChange={(e) => setP(periodFor("quarter", new Date(y, (Number(e.target.value) - 1) * 3, 15)))}>
              {[1, 2, 3, 4].map((q) => <option key={q} value={q}>Trimestre {q}</option>)}
            </Select>
            <Select aria-label="Año" value={y} className="max-w-[120px]"
              onChange={(e) => setP(periodFor("quarter", new Date(Number(e.target.value), s.getMonth(), 15)))}>
              {years.map((x) => <option key={x}>{x}</option>)}
            </Select>
          </>
        )}
        {p.mode === "year" && (
          <Select aria-label="Año" value={y} className="max-w-[140px]"
            onChange={(e) => setP(periodFor("year", new Date(Number(e.target.value), 0, 15)))}>
            {years.map((x) => <option key={x}>{x}</option>)}
          </Select>
        )}
        {p.mode === "custom" && (
          <>
            <label className="min-w-[150px] flex-1">
              <span className="t-label">Desde</span>
              <Input type="date" value={p.start} max={p.end} onChange={(e) => e.target.value && setP({ ...p, start: e.target.value })} />
            </label>
            <label className="min-w-[150px] flex-1">
              <span className="t-label">Hasta</span>
              <Input type="date" value={p.end} min={p.start} onChange={(e) => e.target.value && setP({ ...p, end: e.target.value })} />
            </label>
          </>
        )}
        <p className="ml-auto self-center text-sm font-semibold text-ink-2 first-letter:uppercase">{periodLabel(p)}</p>
      </div>
    </Card>
  );
}

/* ---------------- Controles ---------------- */
export function Select({ className, children, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cx(
        "h-12 w-full rounded-input border border-line bg-surface-2 px-3 text-base text-ink focus:border-orchid focus:outline-none",
        className,
      )}
      {...rest}
    >
      {children}
    </select>
  );
}

export function TextArea({ className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      rows={2}
      className={cx("w-full rounded-input border border-line bg-surface-2 p-3 text-base focus:border-orchid focus:outline-none", className)}
      {...rest}
    />
  );
}

export function MoneyInput({ value, onChange, ...rest }: { value: string; onChange: (v: string) => void; placeholder?: string; "aria-label"?: string }) {
  return (
    <div className="relative">
      <span className="pointer-events-none absolute inset-y-0 left-3.5 grid place-items-center text-ink-2">$</span>
      <Input inputMode="decimal" value={value} onChange={(e) => onChange(cleanAmount(e.target.value))} className="pl-7 tabular-nums" placeholder="0.00" {...rest} />
    </div>
  );
}

export function useMeta() {
  return useQuery({ queryKey: ["finance", "meta"], queryFn: () => fin<Meta>("/meta"), staleTime: 30_000 });
}

/** Refresca todo lo de Finanzas después de registrar algo (los reportes salen del mismo libro). */
export function useRefresh() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["finance"] });
}

export function CategorySelect({ meta, type, value, onChange, includeInactive, placeholder = "Elige una categoría…" }: {
  meta: Meta;
  type: "income" | "expense";
  value: number | "";
  onChange: (id: number | "") => void;
  includeInactive?: boolean;
  placeholder?: string;
}) {
  const cats = meta.categories.filter((c) => c.type === type && (includeInactive || c.active || c.id === value));
  const groups =
    type === "expense"
      ? [
          { label: "Gastos fijos", items: cats.filter((c) => c.classification === "fixed") },
          { label: "Gastos variables", items: cats.filter((c) => c.classification !== "fixed") },
        ]
      : [{ label: "Ingresos", items: cats }];
  return (
    <Select value={value} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : "")}>
      <option value="">{placeholder}</option>
      {groups.map((g) => (
        <optgroup key={g.label} label={g.label}>
          {g.items.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </optgroup>
      ))}
    </Select>
  );
}

export function AccountSelect({ meta, value, onChange, placeholder = "Elige la cuenta…" }: {
  meta: Meta;
  value: number | "";
  onChange: (id: number | "") => void;
  placeholder?: string;
}) {
  return (
    <Select value={value} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : "")}>
      <option value="">{placeholder}</option>
      {meta.accounts.filter((a) => a.active || a.id === value).map((a) => (
        <option key={a.id} value={a.id}>
          {a.name} · {mxn(a.balance)}
        </option>
      ))}
    </Select>
  );
}

/** Cuenta sugerida según el método (Ajustes de Finanzas). */
export function defaultAccount(meta: Meta, method: string): number | "" {
  const s = meta.settings;
  return ({ cash: s.cash_account, transfer: s.transfer_account, card: s.card_account } as Record<string, number | null>)[method] ?? s.other_account ?? "";
}

export function AttachmentField({ value, onChange }: { value: { id: number; name: string } | null; onChange: (v: { id: number; name: string } | null) => void }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  return (
    <div>
      <span className="t-label">Comprobante (opcional)</span>
      {value ? (
        <div className="mt-1.5 flex h-12 items-center gap-2 rounded-input border border-line bg-surface-2 px-3">
          <Paperclip className="size-4 text-ink-2" />
          <a href={attachmentUrl(value.id)} target="_blank" rel="noreferrer" className="flex-1 truncate text-sm font-medium underline">
            {value.name}
          </a>
          <button type="button" aria-label="Quitar comprobante" onClick={() => onChange(null)} className="grid size-8 place-items-center rounded-full hover:bg-surface">
            <X className="size-4" />
          </button>
        </div>
      ) : (
        <label className={cx("mt-1.5 flex h-12 cursor-pointer items-center justify-center gap-2 rounded-input border border-dashed border-line text-sm font-semibold text-ink-2 hover:bg-surface-2", busy && "opacity-60")}>
          <Upload className="size-4" /> {busy ? "Subiendo…" : "Subir PDF, foto o XML"}
          <input
            type="file"
            className="sr-only"
            accept="application/pdf,image/*,.xml"
            disabled={busy}
            onChange={async (e) => {
              const f = e.target.files?.[0];
              if (!f) return;
              setBusy(true);
              try {
                onChange(await uploadAttachment(f));
              } catch (err) {
                toast((err as Error).message, "error");
              } finally {
                setBusy(false);
                e.target.value = "";
              }
            }}
          />
        </label>
      )}
    </div>
  );
}

/* ---------------- Presentación ---------------- */
export function Kpi({ label, value, sub, delta, goodWhenUp = true, hint }: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  delta?: number | null;
  goodWhenUp?: boolean;
  hint?: string;
}) {
  const good = delta === null || delta === undefined ? null : goodWhenUp ? delta >= 0 : delta <= 0;
  return (
    <Card className="flex min-w-0 flex-col gap-1 p-3.5" title={hint}>
      <p className="t-label truncate">{label}</p>
      <p className="truncate text-xl font-extrabold tabular-nums lg:text-2xl">{value}</p>
      {(sub || (delta !== null && delta !== undefined)) && (
        <p className="flex flex-wrap items-center gap-1.5 text-xs text-ink-2">
          {delta !== null && delta !== undefined && (
            <span className={cx("inline-flex items-center gap-0.5 font-semibold", good ? "text-success" : "text-danger")}>
              {delta >= 0 ? <TrendingUp className="size-3.5" /> : <TrendingDown className="size-3.5" />}
              {pctTxt(delta, true)}
            </span>
          )}
          {sub}
        </p>
      )}
    </Card>
  );
}

const STATUS: Record<string, { label: string; color: string }> = {
  pending: { label: "Pendiente", color: "var(--warning)" },
  partial: { label: "Parcial", color: "var(--warning)" },
  paid: { label: "Pagada", color: "var(--success)" },
  overdue: { label: "Vencida", color: "var(--danger)" },
  cancelled: { label: "Cancelada", color: "var(--text-2)" },
  active: { label: "Vigente", color: "var(--success)" },
  disposed: { label: "Dada de baja", color: "var(--text-2)" },
  meta_cumplida: { label: "Meta cumplida", color: "var(--success)" },
  en_camino: { label: "En camino", color: "var(--warning)" },
  por_debajo: { label: "Por debajo", color: "var(--danger)" },
  excedido: { label: "Excedido", color: "var(--danger)" },
  al_limite: { label: "Al límite", color: "var(--warning)" },
  dentro: { label: "Dentro", color: "var(--success)" },
  sin_presupuesto: { label: "Sin presupuesto", color: "var(--text-2)" },
};

export function Pill({ status, label }: { status: string; label?: string }) {
  const s = STATUS[status] ?? { label: status, color: "var(--text-2)" };
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-surface-2 px-2.5 py-0.5 text-xs font-semibold text-ink">
      <span className="size-2 rounded-full" style={{ background: s.color }} aria-hidden />
      {label ?? s.label}
    </span>
  );
}

export function ExportButtons({ report, params, disabled }: { report: string; params?: Query; disabled?: boolean }) {
  const toast = useToast();
  const [busy, setBusy] = useState<"" | "pdf" | "xlsx">("");
  const run = async (f: "pdf" | "xlsx") => {
    setBusy(f);
    try {
      await download(report, f, params);
    } catch (e) {
      toast((e as Error).message, "error");
    } finally {
      setBusy("");
    }
  };
  return (
    <div className="flex gap-2">
      <Button variant="secondary" size="sm" icon={FileText} loading={busy === "pdf"} disabled={disabled} onClick={() => run("pdf")}>
        PDF
      </Button>
      <Button variant="secondary" size="sm" icon={FileSpreadsheet} loading={busy === "xlsx"} disabled={disabled} onClick={() => run("xlsx")}>
        Excel
      </Button>
    </div>
  );
}

export function Header({ title, sub, right }: { title: string; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1 className="t-h2">{title}</h1>
        {sub && <p className="mt-1 text-sm text-ink-2">{sub}</p>}
      </div>
      {right && <div className="flex flex-wrap gap-2">{right}</div>}
    </div>
  );
}

export function Notice({ children, tone = "warning" }: { children: ReactNode; tone?: "warning" | "info" }) {
  return (
    <div className={cx("mb-4 flex gap-2 rounded-card border p-3 text-sm", tone === "warning" ? "border-warning/40 bg-warning/10" : "border-line bg-surface-2")}>
      <AlertTriangle className={cx("mt-0.5 size-4 shrink-0", tone === "warning" ? "text-warning" : "text-ink-2")} />
      <div>{children}</div>
    </div>
  );
}

/** Pide el motivo antes de cancelar (nada se borra: se registra una reversión). */
export function ReasonSheet({ open, title, onClose, onConfirm, busy, hint }: {
  open: boolean;
  title: string;
  onClose: () => void;
  onConfirm: (reason: string) => void;
  busy?: boolean;
  hint?: string;
}) {
  const [reason, setReason] = useState("");
  return (
    <Sheet open={open} onClose={onClose} title={title}>
      <div className="space-y-4">
        <p className="text-sm text-ink-2">{hint ?? "No se borra nada: se registra un movimiento de reversión y queda en la bitácora."}</p>
        <Field label="Motivo">
          <TextArea value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Ej. capturado por error" />
        </Field>
        <Button full variant="dark" loading={busy} disabled={reason.trim().length < 3} onClick={() => onConfirm(reason.trim())}>
          Confirmar
        </Button>
      </div>
    </Sheet>
  );
}

/** Tabla con scroll horizontal propio (la página nunca se desborda). */
export function TableWrap({ children }: { children: ReactNode }) {
  return (
    <Card className="overflow-hidden p-0">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-sm tabular-nums">{children}</table>
      </div>
    </Card>
  );
}
export const th = "px-3 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-ink-2";
export const td = "px-3 py-2.5";

export function SearchInput({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return <Input type="search" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} className="min-w-0 flex-1" />;
}

export function useToday() {
  return useMemo(() => isoDate(new Date()), []);
}

/* ---------------- Gráficas (tokens validados de la marca) ---------------- */
export const chartAxis = { tick: { fill: "var(--text-2)", fontSize: 12 }, axisLine: false, tickLine: false } as const;
export const tooltipStyle = { background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 12, color: "var(--text)" };
export const SERIES = { income: "var(--series-water)", expense: "var(--series-fat)", profit: "var(--series-muscle)", muted: "var(--unknown-slice)" };

export function Legend({ items }: { items: { label: string; color: string; dashed?: boolean }[] }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
      {items.map((i) => (
        <span key={i.label} className="inline-flex items-center gap-1.5">
          {i.dashed ? (
            <svg width="16" height="4" aria-hidden><line x1="0" y1="2" x2="16" y2="2" stroke={i.color} strokeWidth="2" strokeDasharray="4 3" /></svg>
          ) : (
            <span className="size-2.5 rounded-sm" style={{ background: i.color }} aria-hidden />
          )}
          {i.label}
        </span>
      ))}
    </div>
  );
}

export function SectionLabel({ children }: { children: ReactNode }) {
  return <h2 className="mb-2 font-display text-xl font-bold uppercase text-orchid">{children}</h2>;
}
