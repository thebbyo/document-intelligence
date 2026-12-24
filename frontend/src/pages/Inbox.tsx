import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError, type Doc } from "../api";
import { duration, size } from "../format";
import { useAdd } from "../intake";
import { DocProgress, Notice, Pager } from "../ui";

const LIMIT = 50;
const SAMPLES = ["invoice-bundle.pdf", "scanned-invoice.pdf", "phone-photo.jpg", "purchase-register.xlsx"];
/** The supplier's own set of the same invoices, for the cross-check. */
const SAMPLE_COPY = "supplier-copies.pdf";

export function Inbox() {
  const add = useAdd();
  const client = useQueryClient();
  const picker = useRef<HTMLInputElement>(null);
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [problem, setProblem] = useState("");
  const docs = useQuery({
    queryKey: ["documents", status, offset], queryFn: () => api.documents({ status, offset, limit: LIMIT }), placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.documents.some((d) => d.status === "queued" || d.status === "processing") ? 800 : 5000),
  });
  const act = useMutation({
    mutationFn: async ({ doc, what }: { doc: Doc; what: "retry" | "delete" }) => {
      if (what === "delete") {
        if (confirm(`Delete ${doc.filename} and its ${doc.records} records? This cannot be undone.`)) await api.remove(doc.id);
        return;
      }
      try {
        await api.reprocess(doc.id);
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 409 && doc.records)) throw e;
        if (confirm(`${e.message} Continue anyway?`)) await api.reprocess(doc.id, true);
      }
    },
    onError: (e) => setProblem(e.message),
    onSettled: () => client.invalidateQueries({ queryKey: ["documents"] }),
  });
  const loadSamples = async () => {
    const [copy, ...got] = await Promise.all([SAMPLE_COPY, ...SAMPLES].map(async (n) => new File([await (await fetch(`/samples/${n}`)).blob()], n)));
    await add(got);
    await add([copy!], true);
  };
  const rows = docs.data?.documents ?? [];
  return (
    <main>
      <section className="intake">
        <div>
          <h1>Add documents</h1>
          <p>Drop files anywhere, or paste a screenshot or text with Ctrl+V. PDF, JPG, PNG, TIFF, XLSX, XLS and CSV.</p>
        </div>
        <div className="actions">
          <button className="primary" onClick={() => picker.current?.click()}>Choose files</button>
          <button onClick={() => loadSamples().catch((e: Error) => setProblem(e.message))}>Try sample files</button>
          <input ref={picker} type="file" multiple hidden aria-label="Files to add" accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv,.txt"
            onChange={(e) => { add([...(e.target.files ?? [])]); e.target.value = ""; }} />
        </div>
      </section>
      {problem && <Notice tone="error" action={<button className="quiet" onClick={() => setProblem("")}>Close</button>}>{problem}</Notice>}
      {docs.error && <Notice tone="error">{docs.error.message}</Notice>}
      <div className="bar">
        <h2>Inbox</h2>
        <label className="inline">Show
          <select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
            <option value="">all files</option><option value="processing">in progress</option><option value="completed">done</option>
            <option value="completed_with_errors">with unreadable pages</option><option value="failed">failed</option>
          </select>
        </label>
      </div>
      {docs.isSuccess && !rows.length ? (
        <p className="empty">{status ? "No files match this filter." : "Nothing here yet. Add your own files, or try the samples to see how it works."}</p>
      ) : (
        <div className="scroll">
          <table>
            <thead><tr><th>File</th><th>Progress</th><th className="num">Pages</th><th className="num">Records</th><th className="num">To review</th><th className="num">Time</th><th><span className="sr">Actions</span></th></tr></thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d.id}>
                  <td><Link className="main" to={`/documents/${d.id}`}>{d.filename}</Link><small className="block">{d.error ?? size(d.size_bytes)}{d.is_copy && ", comparison copy"}</small></td>
                  <td><DocProgress doc={d} /></td>
                  <td className="num">{d.page_count || ""}</td>
                  <td className="num">{d.records || ""}</td>
                  <td className="num">{d.needs_review ? <b className="attention">{d.needs_review}</b> : ""}</td>
                  <td className="num nowrap">{duration(d.seconds)}</td>
                  <td className="nowrap end">
                    {!["queued", "processing"].includes(d.status) && <button className="quiet" onClick={() => act.mutate({ doc: d, what: "retry" })}>Run again</button>}
                    <button className="quiet" onClick={() => act.mutate({ doc: d, what: "delete" })}>Delete</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pager offset={offset} limit={LIMIT} total={docs.data?.total ?? 0} go={setOffset} />
    </main>
  );
}
