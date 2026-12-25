import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, MONEY, type CrossCheck, type Doc, type Side } from "../api";
import { LABEL, lineDifference, money } from "../format";
import { Notice } from "../ui";

const STATUS = { mismatch: "Different", missing_right: "Only in A", missing_left: "Only in B", unverified: "Not checked", match: "Matches" } as const;
type Status = keyof typeof STATUS;

export function CrossCheckPage() {
  const [params, setParams] = useSearchParams();
  const run = params.get("run");
  const shown = useQuery({ queryKey: ["cross-check", run], queryFn: () => api.getCrossCheck(run!), enabled: !!run });
  return (
    <main>
      <div className="bar"><h1>Cross-check</h1>{run && <button onClick={() => setParams({})}>New cross-check</button>}</div>
      {!run ? <Setup done={(id) => setParams({ run: id })} /> : shown.error ? <Notice tone="error">{shown.error.message}</Notice> : shown.data && <Result run={shown.data} />}
    </main>
  );
}

function Setup({ done }: { done: (id: string) => void }) {
  const client = useQueryClient();
  const docs = useQuery({ queryKey: ["documents", "for-cross-check"], queryFn: () => api.documents({ limit: 200 }), refetchInterval: 4000 });
  const past = useQuery({ queryKey: ["cross-checks"], queryFn: api.crossChecks });
  const [side, setSide] = useState<Record<string, "a" | "b" | undefined>>({});
  const ready = (docs.data?.documents ?? []).filter((d) => d.records > 0 && !["queued", "processing"].includes(d.status));
  const of = (s: "a" | "b") => ready.filter((d) => side[d.id] === s).map((d) => d.id);
  const go = useMutation({ mutationFn: () => api.crossCheck(of("a"), of("b")), onSuccess: (r) => { client.invalidateQueries({ queryKey: ["cross-checks"] }); done(r.id); } });
  return (
    <>
      <p>Compare two sets of invoices, such as a PDF bundle against an Excel register, or your PDFs against a supplier's. Put each file in set A or set B.</p>
      {docs.isSuccess && ready.length < 2 ? <p className="empty">You need at least two processed files. <Link to="/">Add files in the inbox</Link></p> : (
        <div className="scroll"><table>
          <thead><tr><th>File</th><th className="num">Invoices</th><th>Compare as</th></tr></thead>
          <tbody>{ready.map((d) => <Choice key={d.id} doc={d} value={side[d.id]} set={(v) => setSide({ ...side, [d.id]: v })} />)}</tbody>
        </table></div>
      )}
      {go.error && <Notice tone="error">{go.error.message}</Notice>}
      <div className="commit"><button className="primary" disabled={!of("a").length || !of("b").length || go.isPending} onClick={() => go.mutate()}>Compare A with B</button></div>
      {!!past.data?.reconciliations.length && <><h2>Earlier cross-checks</h2><ul className="past">{past.data.reconciliations.slice(0, 8).map((p) => (
        <li key={p.id}><button className="link" onClick={() => done(p.id)}>{p.summary.left_files.join(", ")} against {p.summary.right_files.join(", ")}</button> <small>{new Date(p.created_at).toLocaleString()}</small></li>
      ))}</ul></>}
    </>
  );
}

function Choice({ doc, value, set }: { doc: Doc; value?: "a" | "b"; set: (v?: "a" | "b") => void }) {
  return (
    <tr>
      <td>{doc.filename}</td><td className="num">{doc.records.toLocaleString()}</td>
      <td><div className="filters" role="group" aria-label={`Set for ${doc.filename}`}>
        {(["a", "b"] as const).map((s) => <button key={s} aria-pressed={value === s} onClick={() => set(value === s ? undefined : s)}>Set {s.toUpperCase()}</button>)}
      </div></td>
    </tr>
  );
}

function Result({ run }: { run: CrossCheck }) {
  const { summary: s, rows } = run;
  const [only, setOnly] = useState<Status | "">("");
  const problems = s.mismatch + s.missing_left + s.missing_right;
  const open = s.unverified ?? 0; // absent in cross-checks saved before this status existed
  const list = rows.filter((r) => (only ? r.status === only : true));
  const text = (field: string, v: string | null) => (MONEY.has(field) ? money(v) : v) || "empty";
  return (
    <>
      <p className="verdict">{problems ? <><b>{problems} of {rows.length}</b> invoices do not agree.</> : open ? null : <>All <b>{rows.length}</b> invoices agree.</>}
        {open > 0 && <> <b>{open}</b> could not be checked, because a total is missing.</>}</p>
      <p>A is {s.left_files.join(", ")} ({s.left_count} invoices). B is {s.right_files.join(", ")} ({s.right_count} invoices).</p>
      <table className="totals">
        <thead><tr><th>Currency</th><th className="num">Total in A</th><th className="num">Total in B</th><th className="num">Difference</th></tr></thead>
        <tbody>{s.totals.map((t) => <tr key={t.currency}><td>{t.currency}</td><td className="num">{money(t.left)}</td><td className="num">{money(t.right)}</td><td className="num"><b>{money(t.gap)}</b></td></tr>)}</tbody>
      </table>
      <div className="bar">
        <div className="filters" role="group" aria-label="Filter results">
          <button aria-pressed={!only} onClick={() => setOnly("")}>All <span>{rows.length}</span></button>
          {(Object.keys(STATUS) as Status[]).map((k) => <button key={k} aria-pressed={only === k} onClick={() => setOnly(k)}>{STATUS[k]} <span>{s[k] ?? 0}</span></button>)}
        </div>
        <a className="button" href={`/api/reconciliations/${run.id}/export.csv`}>Export (CSV)</a>
      </div>
      <div className="scroll"><table>
        <thead><tr><th>Result</th><th>Invoice in A</th><th>Invoice in B</th><th>What differs</th></tr></thead>
        <tbody>{list.slice(0, 500).map((r, n) => (
          <tr key={n}>
            <td className="nowrap"><span className={`tag ${r.status === "match" ? "valid" : r.status === "mismatch" ? "failed" : "needs_review"}`}>{STATUS[r.status]}</span></td>
            <td><Entry of={r.left} /></td><td><Entry of={r.right} /></td>
            <td>{r.differences.map((d) => <div key={d.field}>{LABEL[d.field]}: <b>{text(d.field, d.left)}</b> in A, <b>{text(d.field, d.right)}</b> in B</div>)}
              {r.lines?.map((d, i) => <div key={i}>{d.line ?? "A line without a description"}: <b>{lineDifference(d)}</b></div>)}
              {r.status === "unverified" && <div>The total could not be compared. Open the record and fill it in.</div>}
              {!!r.unchecked?.length && <small>Not in both files: {r.unchecked.map((u) => LABEL[u]?.toLowerCase()).join(", ")}</small>}</td>
          </tr>
        ))}</tbody>
      </table></div>
      {list.length > 500 && <p className="hint">The first 500 rows are shown. The export has all {list.length.toLocaleString()}.</p>}
    </>
  );
}

function Entry({ of }: { of: Side | null }) {
  if (!of) return <span className="missing">not there</span>;
  return <><Link className="main" to={`/documents/${of.document_id}?record=${of.id}`}>{of.invoice_number ?? "No number"}</Link><small className="block">{of.supplier_name}, {money(of.total)} {of.currency}</small></>;
}
