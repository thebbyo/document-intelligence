import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, type Field } from "../api";
import { DocProgress, Notice, RecordTable } from "../ui";
import { RecordForm } from "../RecordForm";
import { Viewer } from "../Viewer";

export function DocumentPage() {
  const { id = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const [field, setField] = useState<Field | null>(null);
  const [page, setPage] = useState(1);
  const doc = useQuery({
    queryKey: ["document", id], queryFn: () => api.document(id),
    refetchInterval: (q) => (["queued", "processing"].includes(q.state.data?.status ?? "") ? 1000 : false),
  });
  const list = useQuery({ queryKey: ["records", id, doc.data?.records, doc.data?.status], queryFn: () => api.records({ document_id: id, limit: 500 }), enabled: !!doc.data?.records });
  const rows = list.data?.records ?? [];
  const chosen = params.get("record") ?? (rows.length === 1 ? rows[0]!.id : null);
  const record = useQuery({ queryKey: ["record", chosen], queryFn: () => api.record(chosen!), enabled: !!chosen });
  const r = record.data;
  const client = useQueryClient();
  const mark = useMutation({ mutationFn: (copy: boolean) => api.markCopy(id, copy), onSuccess: () => client.invalidateQueries() });

  const open = useCallback((next: string | null) => setParams(next ? { record: next } : {}), [setParams]);
  useEffect(() => { setField(null); if (r) setPage(r.page_from); }, [r?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const focus = useCallback((f: Field | null) => {
    setField(f);
    const at = f && r?.evidence[f]?.page;
    if (at) setPage(at);
  }, [r]);

  if (doc.error) return <main><Notice tone="error">{doc.error.message}</Notice></main>;
  if (!doc.data) return <p className="empty">Opening…</p>;
  const d = doc.data;
  const busy = d.status === "queued" || d.status === "processing";
  return (
    <main className="wide">
      <div className="bar">
        <div>
          <p className="crumb"><Link to="/">Inbox</Link></p>
          <h1>{d.filename}</h1>
        </div>
        <div className="actions">
          <label className="inline" title="For cross-checks: a second set of invoices you already have. It is left out of duplicate checks.">
            <input type="checkbox" checked={d.is_copy} disabled={mark.isPending} onChange={(e) => mark.mutate(e.target.checked)} /> Comparison copy
          </label>
          <DocProgress doc={d} />
        </div>
      </div>
      {d.status === "failed" && <Notice tone="error">{d.error}</Notice>}
      {!chosen ? (
        <>
          {rows.length > 0 && <p>{d.records.toLocaleString()} records found in {d.page_count.toLocaleString()} {d.kind === "pdf" || d.kind === "image" ? "pages" : "sheets"}.{d.records > rows.length && ` The first ${rows.length} are listed; use Search for the rest.`}</p>}
          <RecordTable rows={rows} showFile={false} empty={busy ? "Records appear here as soon as they are found." : "No records were found."} />
        </>
      ) : record.error ? <Notice tone="error">{record.error.message}</Notice> : r && (
        <div className="desk">
          <Viewer doc={d} page={page} setPage={setPage} evidence={r.evidence} active={field} />
          <RecordForm key={`${r.id}-${r.version}`} record={r} active={field} focus={focus} open={open} many={rows.length > 1} />
        </div>
      )}
    </main>
  );
}
