"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ACTIVE, API, api, DocSummary, fmtBytes, fmtMs } from "@/lib/api";
import { Button, Card, DocLink, ErrorBox, Progress, StatusBadge } from "@/components/ui";

interface Stats { documents: number; by_status: Record<string, number>; failure_rate: number; invoices: number;
  invoices_needing_review: number; avg_processing_ms: number | null; p95_processing_ms: number | null }

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv";

export default function UploadPage() {
  const [files, setFiles] = useState<File[]>([]);
  const [batch, setBatch] = useState<DocSummary[]>([]);
  const [rejected, setRejected] = useState<{ filename: string; reason: string }[]>([]);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [stats, setStats] = useState<Stats | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const loadStats = useCallback(() => api<Stats>("/stats").then(setStats).catch(() => {}), []);
  useEffect(() => { loadStats(); }, [loadStats]);

  // poll the current batch until every document is finished
  useEffect(() => {
    if (!batch.some((d) => ACTIVE.includes(d.status))) return;
    const t = setInterval(async () => {
      const fresh = await Promise.all(batch.map((d) => ACTIVE.includes(d.status) ? api<DocSummary>(`/documents/${d.id}`).catch(() => d) : d));
      setBatch(fresh);
      if (!fresh.some((d) => ACTIVE.includes(d.status))) loadStats();
    }, 1500);
    return () => clearInterval(t);
  }, [batch, loadStats]);

  function add(list: FileList | null) {
    if (!list) return;
    setFiles((f) => [...f, ...Array.from(list)]);
  }

  function upload() {
    if (!files.length) return;
    setErr(null);
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.name));
    // XHR (not fetch) so we can show upload progress for large PDFs
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API}/documents`);
    xhr.upload.onprogress = (e) => e.lengthComputable && setUploadPct(e.loaded / e.total);
    xhr.onload = () => {
      setUploadPct(null);
      if (xhr.status >= 300) { setErr(`Upload failed: ${xhr.status} ${xhr.responseText.slice(0, 200)}`); return; }
      const r = JSON.parse(xhr.responseText);
      setBatch((b) => [...r.accepted, ...b]);
      setRejected(r.rejected);
      setFiles([]);
    };
    xhr.onerror = () => { setUploadPct(null); setErr("Network error during upload"); };
    xhr.send(fd);
  }

  const kpis = stats ? [
    ["Documents", stats.documents], ["Invoices", stats.invoices], ["Need review", stats.invoices_needing_review],
    ["Failure rate", `${(stats.failure_rate * 100).toFixed(1)}%`], ["Avg time / doc", fmtMs(stats.avg_processing_ms)],
  ] : [];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Upload documents</h1>
        <p className="text-sm text-slate-500">Invoices and receipts as PDF (digital or scanned), JPG, PNG, TIFF, XLSX, XLS or CSV. Multiple files at once.</p>
      </div>

      {stats && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {kpis.map(([k, v]) => (
            <Card key={k as string} className="px-4 py-3"><div className="text-xs text-slate-500">{k}</div><div className="text-xl font-semibold">{v}</div></Card>
          ))}
        </div>
      )}

      <Card className="p-6">
        <div onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); add(e.dataTransfer.files); }}
          onClick={() => input.current?.click()}
          className={`flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed px-6 py-12 text-center transition ${drag ? "border-sky-400 bg-sky-50" : "border-slate-300 hover:border-slate-400"}`}>
          <div className="text-3xl">⇪</div>
          <div className="mt-2 font-medium">Drop files here or click to browse</div>
          <div className="text-xs text-slate-500">Up to 50 files per batch · 200 MB per file</div>
          <input ref={input} type="file" multiple accept={ACCEPT} className="hidden" onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
        </div>
        {files.length > 0 && (
          <div className="mt-4 space-y-2">
            <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 text-sm">
              {files.map((f, i) => (
                <li key={i} className="flex items-center justify-between px-3 py-1.5">
                  <span className="truncate">{f.name}</span>
                  <span className="flex items-center gap-3 text-slate-500">{fmtBytes(f.size)}
                    <button className="text-slate-400 hover:text-rose-600" onClick={() => setFiles(files.filter((_, j) => j !== i))}>✕</button></span>
                </li>
              ))}
            </ul>
            <div className="flex items-center gap-3">
              <Button onClick={upload} disabled={uploadPct !== null}>Upload {files.length} file{files.length > 1 ? "s" : ""}</Button>
              {uploadPct !== null && <div className="w-48"><Progress value={uploadPct} /></div>}
            </div>
          </div>
        )}
        <div className="mt-3"><ErrorBox error={err} /></div>
      </Card>

      {rejected.length > 0 && (
        <Card className="p-4">
          <h2 className="mb-2 text-sm font-semibold text-rose-700">Rejected files</h2>
          <ul className="text-sm">{rejected.map((r) => <li key={r.filename}><b>{r.filename}</b>: {r.reason}</li>)}</ul>
        </Card>
      )}

      {batch.length > 0 && (
        <Card>
          <div className="border-b border-slate-100 px-4 py-3 text-sm font-semibold">Processing</div>
          <table className="w-full text-sm">
            <thead><tr className="border-b border-slate-100"><th className="px-4 py-2">File</th><th>Status</th><th className="w-64">Progress</th><th>Invoices</th><th>Time</th></tr></thead>
            <tbody>
              {batch.map((d) => (
                <tr key={d.id} className="border-b border-slate-50 last:border-0">
                  <td className="px-4 py-2"><DocLink id={d.id} name={d.filename} />
                    {d.error && <div className="max-w-md truncate text-xs text-rose-600" title={d.error}>{d.error}</div>}</td>
                  <td><StatusBadge status={d.status} /></td>
                  <td className="pr-6"><Progress value={d.progress} failed={d.status === "failed"} />
                    <div className="mt-0.5 text-xs text-slate-500">{d.stage}{d.page_count ? ` · ${d.pages_done}/${d.page_count} pages` : ""}</div></td>
                  <td>{d.invoice_count}</td>
                  <td>{fmtMs(d.processing_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
