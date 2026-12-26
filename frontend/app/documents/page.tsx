"use client";
import { useCallback, useEffect, useState } from "react";
import { ACTIVE, api, DocStatus, DocSummary, fmtBytes, fmtMs, json } from "@/lib/api";
import { Button, Card, DocLink, ErrorBox, Progress, StatusBadge } from "@/components/ui";

const STATUSES: (DocStatus | "")[] = ["", "queued", "processing", "extracted", "needs_review", "approved", "failed"];

export default function DocumentsPage() {
  const [docs, setDocs] = useState<DocSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [status, setStatus] = useState<DocStatus | "">("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const limit = 25;

  const load = useCallback(async () => {
    const p = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (status) p.set("status", status);
    if (q) p.set("q", q);
    try {
      const r = await api<{ items: DocSummary[]; total: number }>(`/documents?${p}`);
      setDocs(r.items); setTotal(r.total); setErr(null);
    } catch (e) { setErr(String(e)); }
  }, [status, q, offset]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!docs.some((d) => ACTIVE.includes(d.status))) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [docs, load]);

  async function reprocessFailed() {
    const r = await api<{ requeued: string[] }>("/documents/reprocess-failed", json("POST", {}));
    setNote(`${r.requeued.length} failed document(s) re-queued`);
    load();
  }

  return (
    <div className="space-y-4">
      <div className="flex items-end justify-between">
        <div><h1 className="text-2xl font-semibold tracking-tight">Documents</h1><p className="text-sm text-slate-500">{total} documents</p></div>
        <Button variant="ghost" onClick={reprocessFailed}>↻ Reprocess all failed</Button>
      </div>
      {note && <div className="rounded-lg bg-sky-50 px-3 py-2 text-sm text-sky-800">{note}</div>}
      <div className="flex gap-2">
        <input placeholder="Filter by filename, invoice no., supplier…" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} className="w-80" />
        <select value={status} onChange={(e) => { setStatus(e.target.value as DocStatus | ""); setOffset(0); }}>
          {STATUSES.map((s) => <option key={s} value={s}>{s ? s.replace("_", " ") : "All statuses"}</option>)}
        </select>
      </div>
      <ErrorBox error={err} />
      <Card>
        <table className="w-full text-sm">
          <thead><tr className="border-b border-slate-100"><th className="px-4 py-2">File</th><th>Type</th><th>Status</th><th className="w-48">Progress</th><th>Invoices</th><th>Extractor</th><th>Time</th><th>Uploaded</th></tr></thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id} className="border-b border-slate-50 last:border-0 hover:bg-slate-50/60">
                <td className="px-4 py-2"><DocLink id={d.id} name={d.filename} />
                  <div className="text-xs text-slate-400">{fmtBytes(d.size_bytes)}{d.page_count ? ` · ${d.page_count} pages` : ""}{d.duplicate_of ? " · duplicate file" : ""}</div>
                  {d.error && <div className="max-w-sm truncate text-xs text-rose-600" title={d.error}>{d.error}</div>}</td>
                <td className="uppercase text-slate-500">{d.file_type}</td>
                <td><StatusBadge status={d.status} /></td>
                <td className="pr-4"><Progress value={d.progress} failed={d.status === "failed"} /></td>
                <td>{d.invoice_count}{d.needs_review && <span className="ml-1 text-amber-600" title="has invoices needing review">●</span>}</td>
                <td className="text-xs text-slate-500">{d.extractor ?? "–"}</td>
                <td>{fmtMs(d.processing_ms)}</td>
                <td className="text-xs text-slate-500">{new Date(d.created_at).toLocaleString()}</td>
              </tr>
            ))}
            {!docs.length && <tr><td colSpan={8} className="px-4 py-8 text-center text-slate-400">No documents</td></tr>}
          </tbody>
        </table>
      </Card>
      <div className="flex justify-end gap-2">
        <Button variant="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>← Prev</Button>
        <Button variant="ghost" disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>Next →</Button>
      </div>
    </div>
  );
}
