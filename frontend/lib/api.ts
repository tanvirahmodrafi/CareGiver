export type DocStatus = "queued" | "processing" | "extracted" | "needs_review" | "approved" | "failed";

export interface DocSummary {
  id: string; filename: string; file_type: string; size_bytes: number; status: DocStatus; stage: string | null;
  progress: number; page_count: number | null; pages_done: number; error: string | null; extractor: string | null;
  attempts: number; duplicate_of: string | null; processing_ms: number | null; created_at: string; updated_at: string;
  invoice_count: number; needs_review: boolean;
}
export interface DocEvent { stage: string; status: string; duration_ms: number | null; detail: Record<string, unknown>; created_at: string }
export interface DocDetail extends DocSummary { events: DocEvent[] }
export interface LineItem { position?: number; description: string | null; quantity: string | null; unit_price: string | null; amount: string | null }
export interface Issue { id: number; rule: string; severity: "error" | "warning"; field: string | null; message: string }
export interface Correction { field: string; old_value: string | null; new_value: string | null; user: string | null; created_at: string }
export interface Invoice {
  id: string; document_id: string; source_ref: string | null; page_start: number | null; page_end: number | null;
  invoice_number: string | null; invoice_date: string | null; supplier_name: string | null; customer_name: string | null;
  subtotal: string | null; tax: string | null; total: string | null; currency: string | null;
  field_confidence: Record<string, number>; evidence: Record<string, string | null>;
  needs_review: boolean; reviewed: boolean; line_items: LineItem[]; issues: Issue[]; corrections: Correction[];
}
export interface PageText { page_no: number; label: string | null; text: string; ocr_used: boolean; ocr_confidence: number | null }
export interface SearchHit {
  document_id: string; filename: string; page_no: number; score: number; snippet: string; match: string; status: DocStatus;
  invoices: { id: string; invoice_number: string | null; supplier_name: string | null; total: string | null; currency: string | null }[];
}

export const API = "/api/proxy";

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, { cache: "no-store", ...init });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j); } catch {}
    throw new Error(msg);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

export function fmtBytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

export function fmtMs(ms: number | null | undefined) {
  if (ms == null) return "–";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

export function fmtMoney(v: string | null, cur: string | null) {
  if (v == null) return "–";
  const n = Number(v);
  return `${Number.isFinite(n) ? n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : v}${cur ? " " + cur : ""}`;
}

export const ACTIVE: DocStatus[] = ["queued", "processing"];

/** Validation messages come from the backend; drop internal ids and tidy symbols for people. */
export function humanIssue(msg: string) {
  return msg
    .replace(/invoice [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12} in document/gi, "an invoice in")
    .replace(/ != /g, " does not match ");
}

/** Tell other parts of the page (the sidebar's review count) that data changed. */
export const announceChange = () => window.dispatchEvent(new Event("docintel:changed"));
