import { expect, test } from "vitest";
import type { Rec } from "./api";
import { batches, cellOf, changes, lineDifference, money, toDraft, toDraftItems } from "./format";

const rec = {
  kind: "invoice", invoice_number: "A-1", invoice_date: "2025-01-02", supplier_name: "Acme", customer_name: null, currency: "GBP",
  subtotal: "100.0000", tax: "20.0000", total: "120.0000", discount: null, shipping: null,
  line_items: [{ description: "Widget", quantity: "2.0000", unit_price: "50.0000", amount: "100.0000" }],
} as unknown as Rec;

test("money keeps digits a float would lose", () => {
  expect(money("90071992547409931.2500")).toBe("90,071,992,547,409,931.25");
  expect(money("-1234.5000")).toBe("-1,234.50");
  expect(money("0.1250")).toBe("0.125");
  expect(money(null)).toBe("");
});
test("an untouched form sends nothing", () => {
  expect(changes(rec, toDraft(rec), toDraftItems(rec))).toEqual({});
});
test("only edited fields are sent, and an emptied one is null", () => {
  const draft = { ...toDraft(rec), total: "1,250.00", supplier_name: " " };
  expect(changes(rec, draft, toDraftItems(rec))).toEqual({ total: "1250.00", supplier_name: null });
});
test("edited line items are sent whole, without blank rows", () => {
  const items = [...toDraftItems(rec), { description: "", quantity: "", unit_price: "", amount: "" }];
  items[0] = { ...items[0]!, quantity: "3" };
  expect(changes(rec, toDraft(rec), items)).toEqual({ line_items: [{ description: "Widget", quantity: "3", unit_price: "50.00", amount: "100.00" }] });
});
test("a box maps back to its worksheet cell", () => {
  for (const [row, column] of [[0, 0], [4, 7], [299, 2]] as const)
    expect(cellOf([column / 8, row / 300, (column + 1) / 8, (row + 1) / 300], 8, 300)).toEqual({ row, column });
});
test("an upload is split by count and by size", () => {
  const sizes = (list: number[]) => batches(list.map((size) => ({ size })), 3, 100).map((b) => b.map((f) => f.size));
  expect(sizes([1, 1, 1, 1])).toEqual([[1, 1, 1], [1]]);
  expect(sizes([60, 60, 30, 300, 5])).toEqual([[60], [60, 30], [300], [5]]);
  expect(sizes([])).toEqual([]);
});
test("a line difference reads as a sentence", () => {
  expect(lineDifference({ field: "quantity", left: "16.0000", right: "8.0000" })).toBe("quantity 16 in A, 8 in B");
  expect(lineDifference({ field: "unit_price", left: "615.5200", right: "1231.0400" })).toBe("price 615.52 in A, 1,231.04 in B");
  expect(lineDifference({ field: "line", left: null, right: "20.0000" })).toBe("only in B (20.00)");
});
