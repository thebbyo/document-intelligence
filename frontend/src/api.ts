export type Severity = "error" | "warning" | "info";
export type RecordStatus = "valid" | "needs_review" | "approved";
export type DocStatus = "queued" | "processing" | "completed" | "completed_with_errors" | "failed";

export interface Doc {
  id: string; filename: string; kind: "pdf" | "image" | "xlsx" | "xls" | "csv" | "text"; size_bytes: number;
  status: DocStatus; stage: string; page_count: number; pages_done: number; pages_failed: number; error: string | null;
  is_copy: boolean; created_at: string; seconds: number | null; records: number; needs_review: number;
  pages?: { page_no: number; label: string | null; method: string; confidence: number | null; ms: number; error: string | null }[];
}
export interface Evidence {
  confidence: number; text: string; page: number | null; box: [number, number, number, number] | null; source: string; note?: string;
}
export interface Issue {
  code: string; severity: Severity; field: string | null; message: string; suggestion: string | null; related_record_id: string | null;
}
export interface LineItem { description: string | null; quantity: string | null; unit_price: string | null; amount: string | null }

export const FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "discount", "shipping", "tax", "total"] as const;
export type Field = (typeof FIELDS)[number];
export const MONEY = new Set<string>(["subtotal", "discount", "shipping", "tax", "total"]);

export interface Summary extends Record<Field, string | null> {
  id: string; document_id: string; seq: number; origin: string; kind: string; page_from: number; page_to: number; status: RecordStatus;
  extractor: string; version: number; filename: string; file_kind: Doc["kind"]; errors: number; warnings: number; snippet?: string;
}
export interface Rec extends Summary {
  evidence: Partial<Record<Field, Evidence>>; line_items: LineItem[]; issues: Issue[]; next_id: string | null; previous_id: string | null;
  history: { type: string; actor: string; message: string; data: Record<string, { from: unknown; to: unknown }>; created_at: string }[];
}
export interface Side extends Record<Field, string | null> { id: string; document_id: string; filename: string; page_from: number }
export interface CrossCheck {
  id: string; created_at: string;
  summary: Record<"match" | "unverified" | "mismatch" | "missing_right" | "missing_left" | "left_count" | "right_count", number> &
    { totals: { currency: string; left: string; right: string; gap: string }[]; left_files: string[]; right_files: string[] };
  rows: { status: "match" | "unverified" | "mismatch" | "missing_right" | "missing_left"; how: string | null; left: Side | null; right: Side | null;
    differences: { field: string; left: string | null; right: string | null }[]; unchecked?: string[];
    lines?: { line: string | null; field: "quantity" | "unit_price" | "amount" | "line"; left: string | null; right: string | null }[] }[];
}
export interface UploadResult { filename: string; status: "queued" | "already_uploaded" | "rejected"; id?: string; error?: string }

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError(0, "The server cannot be reached. Check that it is running.");
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = body?.detail;
    const text = Array.isArray(detail) ? detail.map((d) => `${d.loc?.at(-1) ?? "value"}: ${d.msg}`).join(". ") : detail;
    throw new ApiError(res.status, text ?? `Request failed (${res.status}).`);
  }
  return body as T;
}
const send = <T>(method: string, path: string, body?: unknown) =>
  call<T>(path, { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });

export const query = (params: Record<string, string | number | undefined | null>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => [k, String(v)])).toString();

export const api = {
  session: () => call<{ name: string; sign_in_required: boolean }>("/session"),
  signIn: (key: string) => send<{ name: string }>("POST", "/session", { key }),
  signOut: () => send<void>("DELETE", "/session"),
  stats: () => call<{ documents: number; failed: number; active: number; pages: number; records: number; needs_review: number; approved: number;
    issues: { code: string; records: number }[]; ai: { provider: string; mode: string; model: string } | null }>("/stats"),
  documents: (p: Record<string, string | number | undefined>) => call<{ documents: Doc[]; total: number }>(`/documents?${query(p)}`),
  document: (id: string) => call<Doc>(`/documents/${id}`),
  events: (id: string) => call<{ events: { id: number; type: string; actor: string; message: string; created_at: string }[] }>(`/documents/${id}/events`),
  page: (id: string, no: number) => call<{ text: string; width: number; height: number; label: string | null; error: string | null }>(`/documents/${id}/pages/${no}`),
  pageImage: (id: string, no: number) => `/api/documents/${id}/pages/${no}/image`,
  upload: (files: File[], copy = false) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    if (copy) form.append("is_copy", "true");
    return call<{ results: UploadResult[] }>("/documents", { method: "POST", body: form });
  },
  paste: (text: string) => send<{ results: UploadResult[] }>("POST", "/documents/text", { text }),
  reprocess: (id: string, discard = false) => send<void>("POST", `/documents/${id}/reprocess`, { discard_corrections: discard }),
  markCopy: (id: string, is_copy: boolean) => send<Doc>("PATCH", `/documents/${id}`, { is_copy }),
  remove: (id: string) => send<void>("DELETE", `/documents/${id}`),
  records: (p: Record<string, string | number | undefined>) => call<{ records: Summary[]; total: number }>(`/records?${query(p)}`),
  record: (id: string) => call<Rec>(`/records/${id}`),
  correct: (id: string, version: number, changes: object) => send<Rec>("PATCH", `/records/${id}`, { version, ...changes }),
  approve: (id: string, version: number) => send<Rec>("POST", `/records/${id}/approve`, { version }),
  search: (p: Record<string, string | number | undefined>) => call<{ records: Summary[] }>(`/search?${query(p)}`),
  crossCheck: (left: string[], right: string[]) => send<CrossCheck>("POST", "/reconciliations", { left, right }),
  getCrossCheck: (id: string) => call<CrossCheck>(`/reconciliations/${id}`),
  crossChecks: () => call<{ reconciliations: Omit<CrossCheck, "rows">[] }>("/reconciliations"),
};
