import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { Doc, Summary } from "./api";
import { money, pages } from "./format";

export function Notice({ tone = "info", children, action }: { tone?: "info" | "error" | "warning" | "good"; children: ReactNode; action?: ReactNode }) {
  return <div className={`notice ${tone}`} role={tone === "error" ? "alert" : "status"}><div>{children}</div>{action}</div>;
}

const RECORD = { valid: "Checked", needs_review: "Needs review", approved: "Approved" } as const;
export const RecordStatus = ({ of }: { of: Summary["status"] }) => <span className={`tag ${of}`}>{RECORD[of]}</span>;

const STAGE: Record<string, string> = { queued: "Waiting", reading: "Reading pages", extracting: "Finding invoices", indexing: "Checking" };
export function DocProgress({ doc }: { doc: Doc }) {
  if (doc.status === "failed") return <span className="tag failed">Failed</span>;
  if (doc.status === "completed") return <span className="tag done">Done</span>;
  if (doc.status === "completed_with_errors") return <span className="tag needs_review">{doc.pages_failed} unreadable {doc.pages_failed === 1 ? "page" : "pages"}</span>;
  const known = doc.stage === "reading" && doc.page_count > 0;
  return (
    <div className="progress">
      <span>{STAGE[doc.stage] ?? "Working"}{known && ` ${doc.pages_done} of ${doc.page_count}`}</span>
      <progress aria-label={`Progress of ${doc.filename}`} max={doc.page_count || 1} value={known ? doc.pages_done : doc.stage === "queued" ? 0 : undefined} />
    </div>
  );
}

export function RecordTable({ rows, showFile = true, empty }: { rows: Summary[]; showFile?: boolean; empty: ReactNode }) {
  if (!rows.length) return <p className="empty">{empty}</p>;
  return (
    <div className="scroll">
      <table>
        <thead><tr><th>Invoice</th><th>Supplier</th><th>Customer</th><th>Date</th><th className="num">Total</th><th>Status</th>{showFile && <th>File</th>}</tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td><Link className="main" to={`/documents/${r.document_id}?record=${r.id}`}>{r.invoice_number ?? (r.kind === "other" ? "Not an invoice" : "No number")}</Link></td>
              <td>{r.supplier_name ?? <Missing />}</td>
              <td>{r.customer_name ?? <Missing />}</td>
              <td className="nowrap">{r.invoice_date ?? <Missing />}</td>
              <td className="num">{r.total ? <>{money(r.total)} <small>{r.currency}</small></> : <Missing />}</td>
              <td className="nowrap"><RecordStatus of={r.status} /></td>
              {showFile && <td className="file">{r.filename} <small>{pages(r)}</small></td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export const Missing = () => <span className="missing">not found</span>;

export function Pager({ offset, limit, total, go }: { offset: number; limit: number; total: number; go: (offset: number) => void }) {
  if (total <= limit) return null;
  return (
    <div className="pager">
      <button onClick={() => go(Math.max(0, offset - limit))} disabled={offset === 0}>Previous</button>
      <span>{(offset + 1).toLocaleString()}–{Math.min(offset + limit, total).toLocaleString()} of {total.toLocaleString()}</span>
      <button onClick={() => go(offset + limit)} disabled={offset + limit >= total}>Next</button>
    </div>
  );
}
