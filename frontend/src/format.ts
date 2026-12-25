import type { LineItem, Rec } from "./api";
import { FIELDS, MONEY } from "./api";

export const LABEL: Record<string, string> = {
  invoice_number: "Invoice number", invoice_date: "Invoice date", supplier_name: "Supplier", customer_name: "Customer", currency: "Currency",
  subtotal: "Subtotal", discount: "Discount", shipping: "Shipping", tax: "Tax", total: "Total", line_items: "Line items",
};
export const ISSUE: Record<string, string> = {
  missing_field: "Missing field", total_mismatch: "Total does not add up", items_mismatch: "Lines do not add up", line_mismatch: "Line is miscalculated",
  duplicate_invoice: "Duplicate invoice", possible_duplicate: "Possible duplicate", low_confidence: "Hard to read", ambiguous_date: "Unclear date",
  invalid_number: "Not a number", negative_amount: "Negative amount", tax_included: "Tax may be included", unusual_tax: "Unusual tax", zero_total: "Zero total",
  future_date: "Future date", old_date: "Very old date", not_an_invoice: "Not an invoice",
};

/** Works on the text, never through a float, so long amounts keep every digit. */
export function money(value: string | null | undefined, group = true): string {
  if (value === null || value === undefined || value === "") return "";
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!m) return value;
  const cents = (m[3] ?? "").replace(/0+$/, "").padEnd(2, "0");
  const whole = group ? m[2]!.replace(/\B(?=(\d{3})+$)/g, ",") : m[2]!;
  return `${m[1]}${whole}.${cents}`;
}
export function plainNumber(value: string | null | undefined): string {
  if (!value) return "";
  return value.includes(".") ? value.replace(/\.?0+$/, "") : value;
}
/** One difference between two copies of an invoice line, in words. */
export function lineDifference(d: { field: string; left: string | null; right: string | null }): string {
  if (d.field === "line") return d.right === null ? `only in A (${money(d.left) || "no amount"})` : `only in B (${money(d.right) || "no amount"})`;
  const show = d.field === "quantity" ? plainNumber : money;
  const name = { quantity: "quantity", unit_price: "price", amount: "amount" }[d.field] ?? d.field;
  return `${name} ${show(d.left)} in A, ${show(d.right)} in B`;
}
export function size(bytes: number): string {
  return bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1e3))} KB` : `${(bytes / 1e6).toFixed(1)} MB`;
}
export function duration(seconds: number | null): string {
  if (seconds === null) return "";
  return seconds < 60 ? `${seconds.toFixed(seconds < 10 ? 1 : 0)} s` : `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
}
export const pages = (r: { page_from: number; page_to: number }) => (r.page_from === r.page_to ? `p. ${r.page_from}` : `p. ${r.page_from}–${r.page_to}`);

export type Draft = Record<string, string> & { kind: string };
export type DraftItem = Record<keyof LineItem, string>;

export function toDraft(r: Rec): Draft {
  const out: Draft = { kind: r.kind };
  for (const f of FIELDS) out[f] = MONEY.has(f) ? money(r[f], false) : r[f] ?? "";
  return out;
}
export const toDraftItems = (r: Rec): DraftItem[] => r.line_items.map((i) => ({
  description: i.description ?? "", quantity: plainNumber(i.quantity), unit_price: money(i.unit_price, false), amount: money(i.amount, false),
}));

/** Only what the person changed goes to the server; an emptied field is sent as null. */
export function changes(r: Rec, draft: Draft, items: DraftItem[]): Record<string, unknown> {
  const before = toDraft(r);
  const out: Record<string, unknown> = {};
  for (const k of Object.keys(draft)) {
    const now = draft[k]!.trim();
    if (now !== before[k]) out[k] = now === "" ? null : MONEY.has(k) ? now.replace(/,/g, "") : now;
  }
  if (JSON.stringify(items) !== JSON.stringify(toDraftItems(r))) {
    out.line_items = items.filter((i) => Object.values(i).some((v) => v.trim())).map((i) => ({
      description: i.description.trim() || null, quantity: number(i.quantity), unit_price: number(i.unit_price), amount: number(i.amount),
    }));
  }
  return out;
}
const number = (v: string) => v.trim().replace(/,/g, "") || null;

/** Which worksheet cell a stored box refers to. The middle is used because edges land on cell borders. */
export function cellOf(box: [number, number, number, number], columns: number, rows: number): { row: number; column: number } {
  return { row: Math.floor(((box[1] + box[3]) / 2) * rows), column: Math.floor(((box[0] + box[2]) / 2) * columns) };
}

/** Splits an upload into requests the server accepts: at most 20 files and about 500 MB each. */
export function batches<T extends { size: number }>(files: T[], count = 20, bytes = 500e6): T[][] {
  const out: T[][] = [];
  let room = 0;
  for (const f of files) {
    if (!out.length || out.at(-1)!.length >= count || f.size > room) { out.push([]); room = bytes; }
    out.at(-1)!.push(f);
    room -= f.size;
  }
  return out;
}
