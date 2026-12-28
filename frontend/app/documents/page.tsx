"use client";
import { useCallback, useEffect, useState } from "react";
import { ACTIVE, api, DocStatus, DocSummary, fmtBytes, fmtMs, json } from "@/lib/api";
import { Button, DocLink, Empty, FileBadge, Icon, Notice, PageHeader, Sheet, StageTrack, StatusPill } from "@/components/ui";

const FILTERS: { v: DocStatus | ""; label: string }[] = [
  { v: "", label: "All" }, { v: "processing", label: "Processing" }, { v: "needs_review", label: "Needs review" },
  { v: "extracted", label: "Ready" }, { v: "approved", label: "Approved" }, { v: "failed", label: "Failed" },
];
const COLS = "md:grid-cols-[minmax(0,1.7fr)_minmax(0,1.2fr)_8rem_4.5rem_4.5rem_7.5rem]";

export default function DocumentsPage() {
  const [docs, setDocs] = useState<DocSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [status, setStatus] = useState<DocStatus | "">("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [failed, setFailed] = useState(0);
  const limit = 25;

  const load = useCallback(async () => {
    const p = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (status) p.set("status", status);
    if (q.trim()) p.set("q", q.trim());
    try {
      const [r, f] = await Promise.all([
        api<{ items: DocSummary[]; total: number }>(`/documents?${p}`),
        api<{ total: number }>("/documents?status=failed&limit=1"),
      ]);
      setDocs(r.items); setTotal(r.total); setFailed(f.total); setErr(null);
    } catch (e) { setErr(String(e).replace("Error: ", "")); }
  }, [status, q, offset]);

  useEffect(() => { const t = setTimeout(load, q ? 250 : 0); return () => clearTimeout(t); }, [load, q]);
  // Keep refreshing while anything is in flight, and for a short while after a retry
  // (retried documents leave the current filter while queued, then come back).
  const [watchUntil, setWatchUntil] = useState(0);
  const busy = !!docs?.some((d) => ACTIVE.includes(d.status));
  useEffect(() => {
    if (!busy && Date.now() > watchUntil) return;
    const t = setInterval(() => { load(); if (!busy && Date.now() > watchUntil) setWatchUntil(0); }, 1500);
    return () => clearInterval(t);
  }, [busy, load, watchUntil]);

  async function reprocessFailed() {
    try {
      const r = await api<{ requeued: string[] }>("/documents/reprocess-failed", json("POST", {}));
      setNote(r.requeued.length ? `Sent ${r.requeued.length} failed document${r.requeued.length > 1 ? "s" : ""} back for processing.` : "No failed documents to retry.");
      setWatchUntil(Date.now() + 15000);
      load();
    } catch (e) { setErr(String(e).replace("Error: ", "")); }
  }

  return (
    <div>
      <PageHeader title="Documents"
        lede={<span className="tnum">{total} document{total === 1 ? "" : "s"}{status ? ` with status ${FILTERS.find((f) => f.v === status)?.label.toLowerCase()}` : ""}{q.trim() ? ` matching “${q.trim()}”` : ""}</span>}
        actions={failed > 0 && <Button variant="secondary" onClick={reprocessFailed}><Icon name="retry" />Retry {failed} failed</Button>} />

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="relative">
          <Icon name="search" className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
          <input aria-label="Filter documents" placeholder="Filename, invoice number or supplier" value={q}
            onChange={(e) => { setQ(e.target.value); setOffset(0); }} className="w-[300px] !pl-8" />
        </div>
        <div role="tablist" aria-label="Status" className="flex flex-wrap gap-1 rounded-lg border border-rule bg-surface p-1">
          {FILTERS.map((f) => (
            <button key={f.v} role="tab" aria-selected={status === f.v} onClick={() => { setStatus(f.v); setOffset(0); }}
              className={`rounded-md px-2.5 py-1 text-[13px] font-medium transition-colors ${status === f.v ? "bg-ink text-white" : "text-ink-soft hover:bg-rule-soft"}`}>
              {f.label}
            </button>
          ))}
        </div>
      </div>

      <div className="mb-3 space-y-2">
        {err && <Notice>{err}</Notice>}
        {note && <Notice tone="ledger">{note}</Notice>}
      </div>

      <Sheet>
        <div className={`hidden gap-6 border-b border-rule bg-paper/60 px-5 py-2.5 text-xs font-medium text-muted md:grid ${COLS}`}>
          <span>Document</span><span>Progress</span><span>Status</span><span className="text-right">Invoices</span><span className="text-right">Time</span><span className="text-right">Uploaded</span>
        </div>
        {docs === null && <div className="px-5 py-10 text-sm text-muted">Loading documents…</div>}
        {docs?.length === 0 && <Empty title={q || status ? "No documents match" : "No documents yet"}>{q || status ? "Try a different filter or clear the search." : "Upload files on the Intake page to get started."}</Empty>}
        <ul>
          {docs?.map((d) => (
            <li key={d.id} className={`grid grid-cols-1 gap-3 border-b border-rule-soft px-5 py-3.5 last:border-0 hover:bg-paper/50 md:items-center md:gap-6 ${COLS}`}>
              <div className="flex min-w-0 items-center gap-3">
                <FileBadge type={d.file_type} name={d.filename} />
                <div className="min-w-0">
                  <div className="truncate"><DocLink id={d.id} name={d.filename} /></div>
                  <div className="tnum truncate text-xs text-muted">
                    {fmtBytes(d.size_bytes)}{d.page_count ? `, ${d.page_count} page${d.page_count === 1 ? "" : "s"}` : ""}
                    {d.duplicate_of && <span className="text-flag">. Same file uploaded before</span>}
                    {d.error && <span className="text-fault" title={d.error}>. {d.error.replace(/^\w+Error: /, "")}</span>}
                  </div>
                </div>
              </div>
              <StageTrack doc={d} compact />
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 md:contents">
                <div><StatusPill status={d.status} /></div>
                <div className="tnum text-sm md:text-right">{d.invoice_count || <span className="text-faint">0</span>}<span className="text-muted md:hidden"> invoice{d.invoice_count === 1 ? "" : "s"}</span></div>
                <div className="tnum text-sm text-muted md:text-right">{fmtMs(d.processing_ms)}</div>
                <div className="tnum text-xs text-muted md:text-right" title={new Date(d.created_at).toLocaleString()}>{when(d.created_at)}</div>
              </div>
            </li>
          ))}
        </ul>
      </Sheet>

      {total > limit && (
        <div className="mt-4 flex items-center justify-between text-sm text-muted">
          <span className="tnum">{offset + 1} to {Math.min(offset + limit, total)} of {total}</span>
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</Button>
            <Button variant="secondary" size="sm" disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>Next</Button>
          </div>
        </div>
      )}
    </div>
  );
}

function when(iso: string) {
  const d = new Date(iso), s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return "Just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
