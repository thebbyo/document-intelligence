import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, query } from "../api";
import { Notice, RecordTable } from "../ui";

const FILTERS = ["supplier", "customer", "invoice_number", "date_from", "date_to", "min_total", "max_total", "currency", "status"] as const;
const EXAMPLES = ["office stationery", "cleaning and hygiene products", "electrical parts", "food delivery"];

export function SearchPage() {
  const [params, setParams] = useSearchParams();
  const [form, setForm] = useState<Record<string, string>>(() => ({ mode: "hybrid", ...Object.fromEntries(params) }));
  const active = Object.fromEntries(params);
  const { q, mode = "hybrid", ...filters } = active;
  const found = useQuery({
    queryKey: ["search", active], placeholderData: keepPreviousData,
    queryFn: async () => (q ? (await api.search({ q, mode, ...filters, limit: 50 })).records : (await api.records({ ...filters, limit: 50 })).records),
  });
  const set = (k: string, v: string) => setForm((f) => ({ ...f, [k]: v }));
  const go = (next: Record<string, string>) => { setForm(next); setParams(query(next)); };
  return (
    <main>
      <div className="bar"><h1>Search</h1><a className="button" href={`/api/records/export.csv?${query(filters)}`}>Export {Object.keys(filters).length ? "filtered" : "all"} records (CSV)</a></div>
      <form className="search" onSubmit={(e) => { e.preventDefault(); go(form); }}>
        <div className="search-main">
          <input type="search" aria-label="Search words or a description" placeholder="Invoice number, name, or what was bought" value={form.q ?? ""} onChange={(e) => set("q", e.target.value)} />
          <select aria-label="Search by" value={form.mode} onChange={(e) => set("mode", e.target.value)}>
            <option value="hybrid">Words and meaning</option><option value="keyword">Exact words</option><option value="semantic">Meaning only</option>
          </select>
          <button className="primary">Search</button>
        </div>
        <details open={Object.keys(filters).length > 0}>
          <summary>Filters</summary>
          <div className="filter-grid">
            {FILTERS.map((f) => (
              <label key={f}>{f.replace("_", " ").replace(/^./, (c) => c.toUpperCase())}
                {f === "status" ? (
                  <select value={form.status ?? ""} onChange={(e) => set("status", e.target.value)}><option value="">Any</option><option value="valid">Checked</option><option value="needs_review">Needs review</option><option value="approved">Approved</option></select>
                ) : <input type={f.startsWith("date") ? "date" : f.endsWith("total") ? "number" : "text"} step="0.01" maxLength={f === "currency" ? 3 : 200} value={form[f] ?? ""} onChange={(e) => set(f, e.target.value)} />}
              </label>
            ))}
          </div>
          <button type="button" className="quiet" onClick={() => go({ q: form.q ?? "", mode: form.mode ?? "hybrid" })}>Clear filters</button>
        </details>
      </form>
      {!q && <p className="hint">Search by meaning finds goods you describe in your own words: {EXAMPLES.map((e) => <button key={e} className="link" onClick={() => go({ ...form, q: e })}>{e}</button>)}</p>}
      {found.error && <Notice tone="error">{found.error.message}</Notice>}
      {found.data && <RecordTable rows={found.data} empty="No records match. Try fewer words, or search by meaning." />}
    </main>
  );
}
