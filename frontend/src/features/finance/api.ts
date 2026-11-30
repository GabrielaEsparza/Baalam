/** Cliente de /api/finance (sesión + CSRF). El backend responde 403 a cualquier cuenta no autorizada. */
import { ApiError, upload } from "@/api/client";

function getCookie(name: string): string | null {
  const m = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return m ? decodeURIComponent(m[1]) : null;
}

async function csrfToken() {
  let token = getCookie("csrftoken");
  if (!token) {
    await fetch("/api/auth/csrf", { credentials: "include" });
    token = getCookie("csrftoken");
  }
  return token;
}

export type Query = Record<string, string | number | boolean | null | undefined>;

export function qs(params?: Query) {
  if (!params) return "";
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

export async function fin<T>(path: string, opts: { method?: string; body?: unknown; query?: Query } = {}): Promise<T> {
  const method = opts.method ?? "GET";
  const headers: Record<string, string> = {};
  if (method !== "GET") {
    const t = await csrfToken();
    if (t) headers["X-CSRFToken"] = t;
    headers["Content-Type"] = "application/json";
  }
  let res: Response;
  try {
    res = await fetch(`/api/finance${path}${qs(opts.query)}`, {
      method,
      credentials: "include",
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
  } catch {
    throw new ApiError("Sin conexión. Revisa tu señal e intenta de nuevo.", 0, "offline");
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = "Algo salió mal. Intenta de nuevo.";
    if (typeof body.detail === "string") msg = body.detail;
    else if (Array.isArray(body.detail)) {
      const first = body.detail[0];
      msg = first?.msg ? `Revisa el formulario: ${String(first.loc?.slice(-1)[0] ?? "")} ${first.msg}`.trim() : "Revisa los datos del formulario.";
    }
    throw new ApiError(msg, res.status, body.code);
  }
  return body as T;
}

export const post = <T,>(path: string, body?: unknown) => fin<T>(path, { method: "POST", body: body ?? {} });
export const put = <T,>(path: string, body: unknown) => fin<T>(path, { method: "PUT", body });
export const patch = <T,>(path: string, body: unknown) => fin<T>(path, { method: "PATCH", body });
export const del = <T,>(path: string) => fin<T>(path, { method: "DELETE" });

/** Descarga un reporte exportado (PDF/Excel). */
export async function download(report: string, format: "pdf" | "xlsx", params: Query = {}) {
  const res = await fetch(`/api/finance/export/${report}${qs({ ...params, format })}`, { credentials: "include" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(typeof body.detail === "string" ? body.detail : "No se pudo exportar.", res.status);
  }
  const blob = await res.blob();
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? `reporte.${format}`;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export const uploadAttachment = (file: File) => upload<{ id: number; name: string }>("/api/finance/attachments", file);
export const attachmentUrl = (id: number) => `/api/finance/attachments/${id}`;

export const newKey = () =>
  typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;

/* ---------------- Tipos ---------------- */
export type Money = string; // decimal exacto como texto

export interface Category {
  id: number;
  code: string;
  name: string;
  type: "income" | "expense";
  line: string;
  line_label: string;
  classification: "fixed" | "variable" | "";
  active: boolean;
  system: boolean;
}
export interface MoneyAccount {
  id: number;
  name: string;
  kind: "cash" | "bank" | "terminal" | "other";
  kind_label: string;
  notes: string;
  active: boolean;
  balance: Money;
}
export interface Meta {
  categories: Category[];
  accounts: MoneyAccount[];
  members: { id: number; name: string }[];
  lines: Record<"income" | "expense", { value: string; label: string }[]>;
  settings: {
    cash_account: number | null;
    transfer_account: number | null;
    card_account: number | null;
    other_account: number | null;
    variable_cost_per_member: Money | null;
    receivable_days: number;
  };
  today: string;
}
export interface IncomeRow {
  id: number;
  concept: string;
  category_id: number;
  category: string;
  line: string;
  amount: Money;
  recognized_on: string;
  service_end: string | null;
  collected_on: string | null;
  due_on: string | null;
  customer_id: number | null;
  customer_name: string;
  method: string;
  money_account: string | null;
  reference: string;
  description: string;
  attachment_id: number | null;
  status: "active" | "cancelled";
  cancel_reason: string;
  from_membership: boolean;
  registered_by: string | null;
  receivable: { id: number; status: string; balance: Money } | null;
}
export interface ExpenseRow {
  id: number;
  concept: string;
  category_id: number;
  category: string;
  classification: string;
  amount: Money;
  recognized_on: string;
  service_end: string | null;
  paid_on: string | null;
  due_on: string | null;
  supplier: string;
  method: string;
  money_account: string | null;
  reference: string;
  notes: string;
  attachment_id: number | null;
  status: "active" | "cancelled";
  payment_status: string;
  cancel_reason: string;
  recurring_id: number | null;
  payable_id: number | null;
  balance: Money;
}
export interface Aging {
  key: string;
  label: string;
  amount: Money;
}
export interface ReceivableRow {
  id: number;
  income_id: number;
  customer_name: string;
  concept: string;
  category: string;
  original_amount: Money;
  paid_amount: Money;
  discount_amount: Money;
  balance: Money;
  issued_on: string;
  due_on: string;
  days_overdue: number;
  status: string;
  cancel_reason: string;
  payments: {
    id: number;
    kind: "payment" | "discount";
    amount: Money;
    date: string;
    method: string;
    account: string;
    reference: string;
    notes: string;
    status: string;
    from_membership: boolean;
  }[];
}
export interface PayableRow {
  id: number;
  expense_id: number | null;
  asset_id: number | null;
  supplier: string;
  concept: string;
  category: string;
  original_amount: Money;
  paid_amount: Money;
  balance: Money;
  issued_on: string;
  due_on: string;
  days_overdue: number;
  status: string;
  attachment_id: number | null;
  recurring: boolean;
  payments: { id: number; amount: Money; date: string; method: string; account: string; reference: string; notes: string; status: string }[];
}
export interface Upcoming {
  date: string;
  concept: string;
  supplier: string;
  amount: Money;
  kind: "payable" | "recurring";
  id: number;
  overdue: boolean;
}
