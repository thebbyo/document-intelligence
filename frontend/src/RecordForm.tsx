import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, FIELDS, MONEY, type Evidence, type Field, type Rec } from "./api";
import { changes, LABEL, money, toDraft, toDraftItems, type Draft, type DraftItem } from "./format";
import { Notice, RecordStatus } from "./ui";

type Props = { record: Rec; active: Field | null; focus: (f: Field | null) => void; open: (id: string | null) => void; many: boolean };
const KIND = { invoice: "Invoice", receipt: "Receipt", credit_note: "Credit note", other: "Something else" };

export function RecordForm({ record: latest, active, focus, open, many }: Props) {
  const client = useQueryClient();
  const [base, setBase] = useState(latest); // what the edits below started from
  const behind = latest.version !== base.version;
  const r = behind ? base : latest;
  const [draft, setDraft] = useState<Draft>(() => toDraft(r));
  const [items, setItems] = useState<DraftItem[]>(() => toDraftItems(r));
  const edits = useMemo(() => changes(r, draft, items), [r, draft, items]);
  const dirty = Object.keys(edits).length > 0;
  const start = (from: Rec) => { setBase(from); setDraft(toDraft(from)); setItems(toDraftItems(from)); };
  // A newer version replaces a form nobody has touched. Typed changes stay until their author decides.
  useEffect(() => { if (behind && !dirty) start(latest); }, [behind, dirty, latest]);
  const store = (next: Rec) => {
    start(next);
    client.setQueryData(["record", r.id], next);
    for (const key of ["records", "documents", "document", "stats", "review"]) client.invalidateQueries({ queryKey: [key] });
  };
  const save = useMutation({ mutationFn: () => api.correct(r.id, r.version, edits), onSuccess: store });
  const approve = useMutation({ mutationFn: () => api.approve(r.id, r.version), onSuccess: store });
  const problem = save.error ?? approve.error;
  const leave = (id: string | null) => { if (!dirty || confirm("Leave without saving your changes?")) open(id); };

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const set = (f: string, v: string) => setDraft((d) => ({ ...d, [f]: v }));
  const setItem = (n: number, k: keyof DraftItem, v: string) => setItems((all) => all.map((i, m) => (m === n ? { ...i, [k]: v } : i)));
  const bad = new Set(r.issues.filter((i) => i.severity !== "info").map((i) => i.field));
  return (
    <form className="record" onSubmit={(e) => { e.preventDefault(); if (dirty) save.mutate(); }}>
      {many && (
        <div className="steps">
          <button type="button" onClick={() => leave(r.previous_id)} disabled={!r.previous_id}>Previous</button>
          <button type="button" onClick={() => leave(r.next_id)} disabled={!r.next_id}>Next</button>
          <button type="button" className="quiet" onClick={() => leave(null)}>All records in this file</button>
        </div>
      )}
      <div className="bar"><h2>{draft.invoice_number || KIND[r.kind as keyof typeof KIND]}</h2><RecordStatus of={r.status} /></div>

      {r.issues.length > 0 && (
        <ul className="issues">
          {r.issues.map((i, n) => {
            const target = i.field && i.suggestion && (FIELDS as readonly string[]).includes(i.field) ? i.field : null;
            return (
              <li key={n} className={i.severity}>
                <span className="sr">{i.severity}: </span><span>{i.message}</span>
                {target && draft[target] !== money(i.suggestion, false) && <button type="button" onClick={() => { set(target, money(i.suggestion, false)); focus(target as Field); }}>Use {money(i.suggestion)}</button>}
                {i.related_record_id && <OpenRelated id={i.related_record_id} />}
              </li>
            );
          })}
        </ul>
      )}

      <div className="fields" onMouseLeave={() => focus(null)}>
        <label className="field"><span>Type</span>
          <select value={draft.kind} onChange={(e) => set("kind", e.target.value)}>{Object.entries(KIND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        </label>
        {FIELDS.map((f) => (
          <label key={f} className={["field", f === active && "on", bad.has(f) && "bad", MONEY.has(f) && "money"].filter(Boolean).join(" ")} onMouseEnter={() => focus(f)}>
            <span>{LABEL[f]}</span>
            <input value={draft[f]} onChange={(e) => set(f, e.target.value)} onFocus={() => focus(f)} type={f === "invoice_date" ? "date" : "text"}
              inputMode={MONEY.has(f) ? "decimal" : undefined} placeholder="not found" autoComplete="off" spellCheck={false} />
            <Source of={r.evidence[f]} />
          </label>
        ))}
      </div>

      <h3>Line items</h3>
      <div className="scroll">
        <table className="items">
          <thead><tr><th>Description</th><th className="num">Quantity</th><th className="num">Unit price</th><th className="num">Amount</th><th><span className="sr">Remove</span></th></tr></thead>
          <tbody>
            {items.map((i, n) => (
              <tr key={n} className={bad.has(`line_items.${n + 1}`) ? "bad" : undefined}>
                {(["description", "quantity", "unit_price", "amount"] as const).map((k) => (
                  <td key={k}><input className={k === "description" ? undefined : "num"} aria-label={`Line ${n + 1} ${k.replace("_", " ")}`} value={i[k]} onChange={(e) => setItem(n, k, e.target.value)} /></td>
                ))}
                <td><button type="button" className="quiet" aria-label={`Remove line ${n + 1}`} onClick={() => setItems(items.filter((_, m) => m !== n))}>×</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <button type="button" className="quiet" onClick={() => setItems([...items, { description: "", quantity: "", unit_price: "", amount: "" }])}>Add a line</button>

      {behind && dirty ? <Notice tone="warning" action={<button type="button" onClick={() => { save.reset(); approve.reset(); start(latest); }}>Discard mine and show theirs</button>}>This record was changed by someone else while you were typing. Your changes are still here, but not saved.</Notice>
        : problem && <Notice tone="error" action={<button type="button" onClick={() => client.invalidateQueries({ queryKey: ["record", r.id] })}>Reload</button>}>{problem.message}</Notice>}
      <div className="commit">
        <button className="primary" disabled={!dirty || behind || save.isPending}>Save changes</button>
        <button type="button" disabled={dirty || r.status === "approved" || approve.isPending} title={dirty ? "Save your changes first" : undefined} onClick={() => approve.mutate()}>
          {r.status === "approved" ? "Approved" : r.errors + r.warnings > 0 ? "Approve anyway" : "Approve"}</button>
        {dirty && <button type="button" className="quiet" onClick={() => { setDraft(toDraft(r)); setItems(toDraftItems(r)); }}>Undo changes</button>}
      </div>

      {r.history.length > 0 && (
        <details><summary>History ({r.history.length})</summary>
          <ol className="history">{r.history.map((h, n) => (
            <li key={n}><b>{h.message}</b> by {h.actor}, {new Date(h.created_at).toLocaleString()}
              {h.type === "corrected" && Object.entries(h.data).map(([k, v]) => <small key={k} className="block">{LABEL[k] ?? k}: {String(v.from ?? "empty")} → {String(v.to ?? "empty")}</small>)}</li>
          ))}</ol>
        </details>
      )}
    </form>
  );
}

const SOURCE: Record<string, string> = { rules: "read", ai: "AI", "rules+ai": "read and AI agree", sheet: "cell", manual: "entered by hand" };
function Source({ of }: { of?: Evidence }) {
  if (!of) return <small />;
  if (of.source === "manual") return <small>{SOURCE.manual}</small>;
  const percent = Math.round(of.confidence * 100);
  return <small className={percent < 60 ? "low" : undefined} title={[`Printed as "${of.text}"`, of.note].filter(Boolean).join(". ")}>{percent}% {SOURCE[of.source]}</small>;
}

function OpenRelated({ id }: { id: string }) {
  const [to, setTo] = useState<string>();
  return to ? <Link to={to}>Open the other one</Link>
    : <button type="button" onClick={() => api.record(id).then((o) => setTo(`/documents/${o.document_id}?record=${o.id}`), () => {})}>Find the other one</button>;
}
