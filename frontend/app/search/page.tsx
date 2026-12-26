"use client";
import Link from "next/link";
import { useState } from "react";
import { api, fmtMoney, SearchHit } from "@/lib/api";
import { Button, Card, ErrorBox, StatusBadge } from "@/components/ui";

function Snippet({ text }: { text: string }) {
  // backend marks keyword hits with << >>; render as <mark> without using innerHTML
  const parts = text.split(/(<<.*?>>)/g);
  return <span>{parts.map((p, i) => p.startsWith("<<") ? <mark key={i}>{p.slice(2, -2)}</mark> : <span key={i}>{p}</span>)}</span>;
}

export default function SearchPage() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [f, setF] = useState({ supplier: "", date_from: "", date_to: "", min_total: "", max_total: "", file_type: "", status: "" });
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(e?: React.FormEvent) {
    e?.preventDefault();
    if (!q.trim()) return;
    setBusy(true); setErr(null);
    const p = new URLSearchParams({ q, mode });
    Object.entries(f).forEach(([k, v]) => v && p.set(k, v));
    try { setHits(await api<SearchHit[]>(`/search?${p}`)); } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  }

  return (
    <div className="space-y-4">
      <div><h1 className="text-2xl font-semibold tracking-tight">Search</h1>
        <p className="text-sm text-slate-500">Keyword (full-text, invoice numbers), semantic (meaning, via embeddings) or hybrid (both, rank-fused).</p></div>
      <form onSubmit={run} className="space-y-2">
        <div className="flex gap-2">
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder='e.g. "office furniture from Acme" or INV-2024-00042' className="flex-1 !py-2 !text-base" />
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="hybrid">Hybrid</option><option value="keyword">Keyword</option><option value="semantic">Semantic</option>
          </select>
          <Button type="submit" disabled={busy}>{busy ? "Searching…" : "Search"}</Button>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <input placeholder="Supplier" value={f.supplier} onChange={(e) => setF({ ...f, supplier: e.target.value })} />
          <label className="flex items-center gap-1 text-slate-500">from <input type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} /></label>
          <label className="flex items-center gap-1 text-slate-500">to <input type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} /></label>
          <input className="w-28" placeholder="Min total" value={f.min_total} onChange={(e) => setF({ ...f, min_total: e.target.value })} />
          <input className="w-28" placeholder="Max total" value={f.max_total} onChange={(e) => setF({ ...f, max_total: e.target.value })} />
          <select value={f.file_type} onChange={(e) => setF({ ...f, file_type: e.target.value })}>
            <option value="">Any type</option>{["pdf", "image", "xlsx", "xls", "csv"].map((t) => <option key={t}>{t}</option>)}
          </select>
          <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
            <option value="">Any status</option>{["extracted", "needs_review", "approved", "failed"].map((t) => <option key={t}>{t}</option>)}
          </select>
        </div>
      </form>
      <ErrorBox error={err} />
      {hits && (
        <div className="space-y-2">
          <div className="text-sm text-slate-500">{hits.length} result{hits.length === 1 ? "" : "s"}</div>
          {hits.map((h) => (
            <Card key={h.document_id} className="p-4">
              <div className="flex items-center justify-between">
                <Link href={`/documents/${h.document_id}`} className="font-medium hover:underline">{h.filename}</Link>
                <div className="flex items-center gap-2 text-xs text-slate-500"><span>page {h.page_no}</span><span className="rounded bg-slate-100 px-1.5">{h.match}</span><span>{h.score.toFixed(3)}</span><StatusBadge status={h.status} /></div>
              </div>
              <p className="mt-1 text-sm text-slate-600"><Snippet text={h.snippet} /></p>
              {h.invoices.length > 0 && <div className="mt-2 flex flex-wrap gap-2 text-xs">{h.invoices.map((i) => (
                <span key={i.id} className="rounded-md bg-slate-50 px-2 py-0.5 ring-1 ring-slate-200">{i.invoice_number ?? "?"} · {i.supplier_name ?? "?"} · {fmtMoney(i.total, i.currency)}</span>
              ))}</div>}
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
