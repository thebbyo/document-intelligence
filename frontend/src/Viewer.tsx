import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type Doc, type Evidence, type Field } from "./api";
import { cellOf, LABEL } from "./format";
import { Notice } from "./ui";

type Props = { doc: Doc; page: number; setPage: (n: number) => void; evidence: Partial<Record<Field, Evidence>>; active: Field | null };

export function Viewer({ doc, page, setPage, evidence, active }: Props) {
  const picture = doc.kind === "pdf" || doc.kind === "image";
  const [zoom, setZoom] = useState(false);
  const failed = doc.pages?.find((p) => p.page_no === page)?.error;
  const label = doc.pages?.find((p) => p.page_no === page)?.label;
  const marks = (Object.entries(evidence) as [Field, Evidence][]).filter(([, e]) => e.page === page && e.box);
  return (
    <section className="viewer" aria-label="Original document">
      <div className="viewer-bar">
        <button onClick={() => setPage(page - 1)} disabled={page <= 1} aria-label="Previous page">‹</button>
        <label className="inline">{picture || doc.kind === "text" ? "Page" : "Sheet"}
          <input type="number" min={1} max={doc.page_count} value={page}
            onChange={(e) => { const n = Number(e.target.value); if (n >= 1 && n <= doc.page_count) setPage(n); }} />
        </label>
        <span>of {doc.page_count.toLocaleString()}{label && doc.kind !== "text" && `: ${label}`}</span>
        <button onClick={() => setPage(page + 1)} disabled={page >= doc.page_count} aria-label="Next page">›</button>
        <span className="grow" />
        {picture && <button onClick={() => setZoom(!zoom)} aria-pressed={zoom}>{zoom ? "Fit width" : "Zoom in"}</button>}
        <a className="button" href={`/api/documents/${doc.id}/file`}>Download</a>
      </div>
      {failed && <Notice tone="warning">{failed}</Notice>}
      {picture ? <Picture key={`${doc.id}-${page}`} src={api.pageImage(doc.id, page)} zoom={zoom} page={page} marks={marks} active={active} />
        : <Grid doc={doc} page={page} marks={marks} active={active} />}
    </section>
  );
}

function Picture({ src, zoom, page, marks, active }: { src: string; zoom: boolean; page: number; marks: [Field, Evidence][]; active: Field | null }) {
  const [state, setState] = useState<"loading" | "ready" | "failed">("loading");
  const here = useRef<HTMLDivElement>(null);
  useEffect(() => { here.current?.scrollIntoView({ block: "nearest", inline: "nearest" }); }, [active, state, zoom]);
  return (
    <div className="sheet-scroll">
      {state === "loading" && <p className="empty">Loading page…</p>}
      {state === "failed" && <p className="empty">This page has no picture to show.</p>}
      <div className={zoom ? "paper zoom" : "paper"} hidden={state !== "ready"}>
        <img src={src} alt={`Page ${page} of the document`} onLoad={() => setState("ready")} onError={() => setState("failed")} />
        {marks.map(([name, e]) => {
          const [x0, y0, x1, y1] = e.box!;
          return <div key={name} ref={name === active ? here : undefined} className={name === active ? "mark on" : "mark"} title={LABEL[name]}
            style={{ left: `${x0 * 100 - 0.4}%`, top: `${y0 * 100 - 0.25}%`, width: `${(x1 - x0) * 100 + 0.8}%`, height: `${(y1 - y0) * 100 + 0.5}%` }} />;
        })}
      </div>
    </div>
  );
}

const AROUND = 100;
function Grid({ doc, page, marks, active }: { doc: Doc; page: number; marks: [Field, Evidence][]; active: Field | null }) {
  const data = useQuery({ queryKey: ["page", doc.id, page], queryFn: () => api.page(doc.id, page), staleTime: Infinity });
  const here = useRef<HTMLTableCellElement>(null);
  useEffect(() => { here.current?.scrollIntoView({ block: "center", inline: "nearest" }); }, [active, data.data]);
  if (data.error) return <Notice tone="error">{data.error.message}</Notice>;
  if (!data.data) return <p className="empty">Loading…</p>;
  if (doc.kind === "text") return <pre className="sheet-scroll plain">{data.data.text}</pre>;
  const rows = data.data.text.split("\n").map((r) => r.split("\t"));
  const spots = new Map(marks.map(([name, e]) => {
    const { row, column } = cellOf(e.box!, data.data.width, data.data.height);
    return [`${row}:${column}`, name] as const;
  }));
  const first = Math.min(...[...spots.keys()].map((k) => Number(k.split(":")[0])), Infinity);
  // Long registers show the rows around the record, not a hundred thousand of them.
  const from = Number.isFinite(first) ? Math.max(0, first - AROUND) : 0;
  return (
    <div className="sheet-scroll">
      <table className="grid"><tbody>
        {rows.slice(from, from + 2 * AROUND).map((cells, i) => (
          <tr key={from + i}><th scope="row">{from + i + 1}</th>
            {cells.map((c, j) => {
              const name = spots.get(`${from + i}:${j}`);
              const on = name !== undefined && (name === active || (!active && name === "invoice_number"));
              return <td key={j} ref={on ? here : undefined} className={name ? (on ? "mark on" : "mark") : undefined}>{c}</td>;
            })}
          </tr>
        ))}
      </tbody></table>
    </div>
  );
}
