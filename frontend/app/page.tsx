"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ACTIVE, announceChange, API, api, DocSummary, fmtBytes, fmtMs } from "@/lib/api";
import { Button, DocLink, Empty, FileBadge, Icon, Notice, PageHeader, Sheet, StageTrack, StatusPill } from "@/components/ui";

interface Stats { documents: number; invoices: number; invoices_needing_review: number; avg_processing_ms: number | null; by_status: Record<string, number> }
type Upload = { loaded: number; total: number; phase: "sending" | "saving" };

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv";
const MAX_FILES = 50;

export default function IntakePage() {
  const [staged, setStaged] = useState<File[]>([]);
  const [sending, setSending] = useState<File[]>([]);
  const [up, setUp] = useState<Upload | null>(null);
  const [recent, setRecent] = useState<DocSummary[] | null>(null);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const [rejected, setRejected] = useState<{ filename: string; reason: string }[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [stats, setStats] = useState<Stats | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const [r, s] = await Promise.all([api<{ items: DocSummary[] }>("/documents?limit=12"), api<Stats>("/stats")]);
      setRecent(r.items); setStats(s);
    } catch (e) { setErr(`Could not reach the server. ${String(e).replace("Error: ", "")}`); }
  }, []);
  useEffect(() => { load(); }, [load]);

  // Poll while anything is waiting or processing; quiet otherwise.
  const busy = !!recent?.some((d) => ACTIVE.includes(d.status));
  useEffect(() => { if (!busy) announceChange(); }, [busy]);
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [busy, load]);

  function add(list: FileList | null) {
    if (!list?.length) return;
    // Copy now: a FileList is live and empties when the input is reset, before the state updater runs.
    const picked = Array.from(list);
    setErr(null);
    setStaged((f) => [...f, ...picked].slice(0, MAX_FILES));
  }

  function upload() {
    if (!staged.length) return;
    const files = staged;
    setErr(null); setRejected([]); setSending(files); setStaged([]);
    const total = files.reduce((n, f) => n + f.size, 0);
    setUp({ loaded: 0, total, phase: "sending" });
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.name));
    // XHR rather than fetch: it reports upload progress, so large scans show real movement.
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API}/documents`);
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      setUp({ loaded: Math.min(e.loaded, total), total, phase: e.loaded >= e.total ? "saving" : "sending" });
    };
    xhr.upload.onload = () => setUp((u) => u && { ...u, loaded: u.total, phase: "saving" });
    xhr.onload = () => {
      setUp(null); setSending([]);
      if (xhr.status >= 300) {
        let detail = xhr.responseText.slice(0, 200);
        try { detail = JSON.parse(xhr.responseText).detail ?? detail; } catch {}
        setErr(`Upload failed (${xhr.status}). ${detail}`); setStaged(files); return;
      }
      const r = JSON.parse(xhr.responseText) as { accepted: DocSummary[]; rejected: { filename: string; reason: string }[] };
      setRejected(r.rejected);
      setFresh(new Set(r.accepted.map((d) => d.id)));
      setRecent((cur) => [...r.accepted, ...(cur ?? []).filter((d) => !r.accepted.some((a) => a.id === d.id))]);
      load();
    };
    xhr.onerror = () => { setUp(null); setSending([]); setStaged(files); setErr("The upload was interrupted. Check your connection and upload again."); };
    xhr.send(fd);
  }

  const active = recent?.filter((d) => ACTIVE.includes(d.status)).length ?? 0;

  return (
    <div>
      <PageHeader title="Intake"
        lede={stats ? <StatsLine s={stats} active={active} /> : "Drop documents to read, check and file them."} />

      {/* ---------------------------------------------------------------- tray */}
      <section aria-label="Upload documents"
        onDragOver={(e) => { e.preventDefault(); if (!up) setDrag(true); }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false); }}
        onDrop={(e) => { e.preventDefault(); setDrag(false); if (!up) add(e.dataTransfer.files); }}
        className={`rounded-[12px] border bg-surface transition-colors ${drag ? "border-ledger bg-ledger-wash/40" : "border-rule"}`}>

        {up ? <Uploading files={sending} up={up} /> : (
          <div className={`m-2 rounded-[8px] border-[1.5px] border-dashed px-6 ${staged.length ? "py-6" : "py-12"} text-center transition-colors ${drag ? "border-ledger" : "border-[#c9d2c5]"}`}>
            <div className="mx-auto grid h-11 w-11 place-items-center rounded-full bg-ledger-wash text-ledger"><Icon name="upload" className="h-5 w-5" /></div>
            <p className="mt-3 text-[15px] font-medium">{drag ? "Release to add these files" : "Drop invoices, receipts or spreadsheets here"}</p>
            <p className="mt-1 text-sm text-muted">PDF (digital or scanned), JPG, PNG, TIFF, Excel or CSV. Up to {MAX_FILES} files, 200 MB each.</p>
            <Button variant="secondary" className="mt-4" onClick={() => input.current?.click()}>Choose files</Button>
            <input ref={input} type="file" multiple accept={ACCEPT} className="sr-only" tabIndex={-1} aria-label="Choose files to upload"
              onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
          </div>
        )}

        {staged.length > 0 && !up && (
          <div className="border-t border-rule-soft px-4 pb-3 pt-3">
            <div className="flex flex-wrap items-center justify-between gap-3 pb-2">
              <span className="tnum text-sm"><b className="font-semibold">{staged.length} file{staged.length > 1 ? "s" : ""}</b> <span className="text-muted">ready, {fmtBytes(staged.reduce((n, f) => n + f.size, 0))}</span></span>
              <div className="flex gap-2">
                <Button variant="quiet" onClick={() => setStaged([])}>Clear</Button>
                <Button onClick={upload}><Icon name="upload" />Upload {staged.length} file{staged.length > 1 ? "s" : ""}</Button>
              </div>
            </div>
            <ul className="max-h-[232px] divide-y divide-rule-soft overflow-y-auto border-t border-rule-soft">
              {staged.map((f, i) => (
                <li key={`${f.name}-${i}`} className="flex items-center gap-3 py-2 pr-1 text-sm">
                  <FileBadge type="" name={f.name} />
                  <span className="min-w-0 flex-1 truncate">{f.name}</span>
                  <span className="tnum text-muted">{fmtBytes(f.size)}</span>
                  <button aria-label={`Remove ${f.name}`} onClick={() => setStaged(staged.filter((_, j) => j !== i))}
                    className="grid h-7 w-7 place-items-center rounded-md text-faint hover:bg-rule-soft hover:text-ink"><Icon name="x" className="h-3.5 w-3.5" /></button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      <div className="mt-3 space-y-2">
        {err && <Notice>{err}</Notice>}
        {rejected.length > 0 && (
          <Notice tone="flag">
            <span className="font-medium">{rejected.length} file{rejected.length > 1 ? "s were" : " was"} not accepted.</span>{" "}
            {rejected.map((r) => `${r.filename}: ${r.reason}`).join("; ")}
          </Notice>
        )}
      </div>

      {/* ---------------------------------------------------------------- live list */}
      <section className="mt-10" aria-labelledby="recent-h">
        <div className="mb-3 flex items-baseline justify-between">
          <h2 id="recent-h" className="text-[17px] font-semibold tracking-[-0.01em]">Recent documents</h2>
          <Link href="/documents" className="text-sm text-ledger hover:underline">View all documents</Link>
        </div>
        <Sheet>
          <div className="hidden grid-cols-[minmax(0,1.6fr)_minmax(0,1.5fr)_8rem_5rem_5rem] gap-6 border-b border-rule bg-paper/60 px-5 py-2.5 text-xs font-medium text-muted md:grid">
            <span>Document</span><span>Progress</span><span>Status</span><span className="text-right">Invoices</span><span className="text-right">Time</span>
          </div>
          {recent === null && <div className="px-5 py-10 text-sm text-muted">Loading documents…</div>}
          {recent?.length === 0 && <Empty title="Nothing here yet">Uploaded documents appear here and update live while they are read and checked.</Empty>}
          <ul>
            {recent?.map((d) => (
              <li key={d.id} className={`grid grid-cols-1 gap-3 border-b border-rule-soft px-5 py-3.5 last:border-0 md:grid-cols-[minmax(0,1.6fr)_minmax(0,1.5fr)_8rem_5rem_5rem] md:items-center md:gap-6 ${fresh.has(d.id) ? "row-in bg-ledger-wash/30" : ""}`}>
                <div className="flex min-w-0 items-center gap-3">
                  <FileBadge type={d.file_type} name={d.filename} />
                  <div className="min-w-0">
                    <div className="truncate"><DocLink id={d.id} name={d.filename} /></div>
                    <div className="tnum truncate text-xs text-muted">
                      {fmtBytes(d.size_bytes)}{d.page_count ? `, ${d.page_count} page${d.page_count === 1 ? "" : "s"}` : ""}
                      {d.duplicate_of && <span className="text-flag">. Same file uploaded before</span>}
                      {d.error && <span className="text-fault">. {d.error.replace(/^\w+Error: /, "")}</span>}
                    </div>
                  </div>
                </div>
                <StageTrack doc={d} />
                <div className="flex items-center gap-4 md:contents">
                  <div><StatusPill status={d.status} /></div>
                  <div className="tnum text-sm md:text-right">{d.invoice_count || <span className="text-faint">0</span>}<span className="text-muted md:hidden"> invoice{d.invoice_count === 1 ? "" : "s"}</span></div>
                  <div className="tnum text-sm text-muted md:text-right">{fmtMs(d.processing_ms)}</div>
                </div>
              </li>
            ))}
          </ul>
        </Sheet>
      </section>
    </div>
  );
}

function StatsLine({ s, active }: { s: Stats; active: number }) {
  const items: [string, string | number, string?][] = [
    [s.documents === 1 ? "document" : "documents", s.documents], [s.invoices === 1 ? "invoice" : "invoices", s.invoices],
    ["waiting for review", s.invoices_needing_review, s.invoices_needing_review ? "text-flag" : undefined],
  ];
  return (
    <span className="tnum flex flex-wrap gap-x-5 gap-y-1">
      {items.map(([k, v, c]) => <span key={k}><b className={`font-semibold ${c ?? "text-ink"}`}>{v}</b> {k}</span>)}
      {active > 0 ? <span className="text-ledger"><b className="font-semibold">{active}</b> processing now</span>
        : s.avg_processing_ms != null && <span><b className="font-semibold text-ink">{fmtMs(s.avg_processing_ms)}</b> average per document</span>}
    </span>
  );
}

/** Upload indicator. Multipart parts are sent in order, so the byte count tells us which file is on the wire. */
function Uploading({ files, up }: { files: File[]; up: Upload }) {
  const pct = up.total ? up.loaded / up.total : 1;
  let offset = 0;
  return (
    <div className="px-6 py-6" aria-live="polite">
      <div className="flex items-baseline justify-between gap-4">
        <p className="text-[15px] font-medium">
          {up.phase === "saving" ? "Saving on the server" : `Uploading ${files.length} file${files.length > 1 ? "s" : ""}`}
        </p>
        <p className="tnum text-sm text-muted">
          {up.phase === "saving" ? "Almost done" : `${fmtBytes(up.loaded)} of ${fmtBytes(up.total)}`}
        </p>
      </div>
      <div className="mt-3 h-2 overflow-hidden rounded-full bg-rule-soft" role="progressbar" aria-label="Upload progress"
        aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct * 100)}>
        <div className={`relative h-full rounded-full bg-ledger transition-[width] duration-300 ${up.phase === "saving" ? "seg-live" : ""}`} style={{ width: `${Math.max(pct, 0.02) * 100}%` }} />
      </div>
      <ul className="mt-4 divide-y divide-rule-soft">
        {files.map((f, i) => {
          const start = offset; offset += f.size;
          const p = Math.min(Math.max((up.loaded - start) / (f.size || 1), 0), 1);
          const state = up.phase === "saving" || p >= 1 ? "sent" : p > 0 ? "sending" : "waiting";
          return (
            <li key={`${f.name}-${i}`} className="flex items-center gap-3 py-2 text-sm">
              <FileBadge type="" name={f.name} />
              <span className="min-w-0 flex-1 truncate">{f.name}</span>
              <span className="tnum w-36 text-right text-xs text-muted">
                {state === "sent" && <span className="inline-flex items-center gap-1 text-settled"><Icon name="check" className="h-3.5 w-3.5" />Sent</span>}
                {state === "sending" && <span className="inline-flex w-full items-center gap-2"><span className="h-1 flex-1 overflow-hidden rounded-full bg-rule-soft"><span className="block h-full bg-ledger" style={{ width: `${p * 100}%` }} /></span>{Math.round(p * 100)}%</span>}
                {state === "waiting" && "Waiting"}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="mt-3 text-xs text-muted">Reading and checking start in the background as soon as the upload finishes. You can leave this page.</p>
    </div>
  );
}
