import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api, type UploadResult } from "./api";
import { batches } from "./format";
import { Notice } from "./ui";

const Add = createContext<(files: File[], copy?: boolean) => Promise<void>>(async () => {});
export const useAdd = () => useContext(Add);

/** Files can be dropped or pasted on any screen, not only on the inbox. */
export function Intake({ children }: { children: ReactNode }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [over, setOver] = useState(false);
  const [sending, setSending] = useState<{ done: number; size: number; total: number } | null>(null);
  const [problems, setProblems] = useState<UploadResult[]>([]);
  const depth = useRef(0);

  const show = useCallback((results: UploadResult[]) => {
    setProblems((old) => [...old, ...results.filter((r) => r.status !== "queued")]);
    client.invalidateQueries({ queryKey: ["documents"] });
  }, [client]);

  const add = useCallback(async (files: File[], copy = false) => {
    if (!files.length) return;
    setProblems([]);
    navigate("/");
    let done = 0;
    for (const part of batches(files)) {
      setSending({ done, size: part.length, total: files.length });
      done += part.length;
      try {
        show((await api.upload(part, copy)).results);
      } catch (e) {
        show(part.map((f) => ({ filename: f.name, status: "rejected", error: (e as Error).message })));
      }
    }
    setSending(null);
  }, [navigate, show]);

  useEffect(() => {
    const paste = (e: ClipboardEvent) => {
      const typing = e.target instanceof HTMLElement && e.target.closest("input, textarea, [contenteditable]");
      const files = [...(e.clipboardData?.files ?? [])];
      if (files.length) {
        e.preventDefault();
        const stamp = new Date().toTimeString().slice(0, 8).replaceAll(":", ".");
        add(files.map((f) => (f.name === "image.png" ? new File([f], `Pasted ${stamp}.png`, { type: f.type }) : f)));
        return;
      }
      const text = e.clipboardData?.getData("text/plain").trim();
      if (typing || !text) return;
      setProblems([]);
      navigate("/");
      api.paste(text).then((r) => show(r.results), (x: Error) => show([{ filename: "Pasted text", status: "rejected", error: x.message }]));
    };
    const files = (e: DragEvent) => e.dataTransfer?.types.includes("Files");
    const enter = (e: DragEvent) => { if (files(e)) { depth.current++; setOver(true); } };
    const leave = (e: DragEvent) => { if (files(e) && --depth.current <= 0) { depth.current = 0; setOver(false); } };
    const hover = (e: DragEvent) => { if (files(e)) e.preventDefault(); };
    const drop = (e: DragEvent) => {
      if (!files(e)) return;
      e.preventDefault();
      depth.current = 0;
      setOver(false);
      add([...e.dataTransfer!.files]);
    };
    const on: [string, (e: never) => void][] = [["paste", paste], ["dragenter", enter], ["dragleave", leave], ["dragover", hover], ["drop", drop]];
    on.forEach(([n, f]) => window.addEventListener(n, f as unknown as EventListener));
    return () => on.forEach(([n, f]) => window.removeEventListener(n, f as unknown as EventListener));
  }, [add, navigate, show]);

  return (
    <Add.Provider value={add}>
      {children}
      {over && <div className="dropping"><p>Drop to add these files</p></div>}
      <div className="toasts">
        {sending && <Notice>Uploading {sending.done + 1}–{sending.done + sending.size} of {sending.total}</Notice>}
        {problems.length > 0 && (
          <Notice tone="warning" action={<button className="quiet" onClick={() => setProblems([])}>Close</button>}>
            {problems.slice(0, 6).map((p, i) => <p key={i}><b>{p.filename}</b>: {p.status === "already_uploaded" ? "already in your inbox, so it was not added again" : p.error}</p>)}
            {problems.length > 6 && <p>and {problems.length - 6} more</p>}
          </Notice>
        )}
      </div>
    </Add.Provider>
  );
}
