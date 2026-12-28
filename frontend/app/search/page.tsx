"use client";
import Link from "next/link";
import { useState } from "react";
import { api, fmtMoney, SearchHit } from "@/lib/api";
import { Button, Empty, Icon, Notice, PageHeader, Sheet, StatusPill } from "@/components/ui";

function Snippet({ text }: { text: string }) {
  // backend marks keyword hits with << >>; render as <mark> without using innerHTML
  const parts = text.split(/(<<.*?>>)/g);
  return <>{parts.map((p, i) => p.startsWith("<<") ? <mark key={i}>{p.slice(2, -2)}</mark> : <span key={i}>{p}</span>)}</>;
}

const MODES = [
  { v: "hybrid", label: "Best match", hint: "Words and meaning together" },
  { v: "keyword", label: "Exact words", hint: "Invoice numbers, names, phrases" },
  { v: "semantic", label: "By meaning", hint: "Finds related wording" },
];
const EMPTY = { supplier: "", date_from: "", date_to: "", min_total: "", max_total: "", file_type: "", status: "" };

export default function SearchPage() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [f, setF] = useState(EMPTY);
  const [showFilters, setShowFilters] = useState(false);
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [asked, setAsked] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const nFilters = Object.values(f).filter(Boolean).length;

  async function run(e?: React.FormEvent) {
    e?.preventDefault();
    if (!q.trim()) return;
    setBusy(true); setErr(null);
    const p = new URLSearchParams({ q: q.trim(), mode });
    Object.entries(f).forEach(([k, v]) => v && p.set(k, v));
    try { setHits(await api<SearchHit[]>(`/search?${p}`)); setAsked(q.trim()); }
    catch (e) { setErr(String(e).replace("Error: ", "")); } finally { setBusy(false); }
  }

  return (
    <div>
      <PageHeader title="Search" lede="Search the text of every document, or narrow down by supplier, date and amount." />
      <form onSubmit={run}>
        <div className="flex flex-wrap gap-2">
          <div className="relative min-w-[260px] flex-1">
            <Icon name="search" className="pointer-events-none absolute left-3 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-faint" />
            <input autoFocus aria-label="Search documents" value={q} onChange={(e) => setQ(e.target.value)}
              placeholder="Try “office chairs”, a supplier name or INV-2024-00042" className="h-11 w-full !rounded-lg !pl-10 !text-[15px]" />
          </div>
          <Button type="submit" disabled={busy || !q.trim()} className="!h-11 !px-5">{busy ? "Searching…" : "Search"}</Button>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <div role="radiogroup" aria-label="Match type" className="flex gap-1 rounded-lg border border-rule bg-surface p-1">
            {MODES.map((m) => (
              <button type="button" key={m.v} role="radio" aria-checked={mode === m.v} title={m.hint} onClick={() => setMode(m.v)}
                className={`rounded-md px-2.5 py-1 text-[13px] font-medium ${mode === m.v ? "bg-ink text-white" : "text-ink-soft hover:bg-rule-soft"}`}>{m.label}</button>
            ))}
          </div>
          <Button type="button" variant="quiet" size="sm" aria-expanded={showFilters} onClick={() => setShowFilters(!showFilters)}>
            Filters{nFilters ? ` (${nFilters})` : ""}<Icon name="chevron" className={`h-3.5 w-3.5 transition-transform ${showFilters ? "-rotate-90" : "rotate-90"}`} />
          </Button>
          {nFilters > 0 && <Button type="button" variant="quiet" size="sm" onClick={() => setF(EMPTY)}>Clear filters</Button>}
        </div>
        {showFilters && (
          <div className="mt-3 grid gap-3 rounded-lg border border-rule bg-surface p-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <Field label="Supplier"><input value={f.supplier} onChange={(e) => setF({ ...f, supplier: e.target.value })} placeholder="Any supplier" className="w-full" /></Field>
            <Field label="Invoice date from"><input type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} className="w-full" /></Field>
            <Field label="Invoice date to"><input type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} className="w-full" /></Field>
            <Field label="Total between">
              <div className="flex items-center gap-1.5">
                <input inputMode="decimal" aria-label="Minimum total" placeholder="Min" value={f.min_total} onChange={(e) => setF({ ...f, min_total: e.target.value })} className="tnum w-full" />
                <span className="text-faint">and</span>
                <input inputMode="decimal" aria-label="Maximum total" placeholder="Max" value={f.max_total} onChange={(e) => setF({ ...f, max_total: e.target.value })} className="tnum w-full" />
              </div>
            </Field>
            <Field label="File type">
              <select value={f.file_type} onChange={(e) => setF({ ...f, file_type: e.target.value })} className="w-full">
                <option value="">Any type</option>
                {[["pdf", "PDF"], ["image", "Image"], ["xlsx", "Excel (xlsx)"], ["xls", "Excel (xls)"], ["csv", "CSV"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </Field>
            <Field label="Status">
              <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })} className="w-full">
                <option value="">Any status</option>
                {[["extracted", "Ready"], ["needs_review", "Needs review"], ["approved", "Approved"], ["failed", "Failed"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </Field>
          </div>
        )}
      </form>

      {err && <div className="mt-4"><Notice>{err}</Notice></div>}

      {hits && (
        <section className="mt-8" aria-live="polite">
          <p className="tnum mb-3 text-sm text-muted">{hits.length} result{hits.length === 1 ? "" : "s"} for “{asked}”</p>
          <Sheet>
            {!hits.length && <Empty title="No matches">Try fewer words, switch to By meaning, or remove filters.</Empty>}
            <ol>
              {hits.map((h) => (
                <li key={`${h.document_id}-${h.page_no}`} className="border-b border-rule-soft px-5 py-4 last:border-0">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Link href={`/documents/${h.document_id}`} className="font-medium hover:text-ledger hover:underline">{h.filename}</Link>
                    <div className="tnum flex items-center gap-3 text-xs text-muted">
                      <span>Page {h.page_no}</span>
                      <span title={`Score ${h.score.toFixed(3)}`}>{h.match === "keyword" ? "Word match" : h.match === "semantic" ? "Meaning match" : "Word and meaning match"}</span>
                      <StatusPill status={h.status} />
                    </div>
                  </div>
                  <p className="mt-1.5 max-w-[78ch] text-sm leading-relaxed text-ink-soft"><Snippet text={h.snippet} /></p>
                  {h.invoices.length > 0 && (
                    <div className="mt-2.5 flex flex-wrap items-center gap-2 text-xs">
                      {h.invoices.length > 1 && <span className="text-muted">Invoices in this document:</span>}
                      {h.invoices.map((i) => (
                        <span key={i.id} className="tnum rounded-md border border-rule-soft bg-paper px-2 py-1 text-ink-soft">
                          <b className="font-medium text-ink">{i.invoice_number ?? "No number"}</b>, {i.supplier_name ?? "unknown supplier"}, {fmtMoney(i.total, i.currency)}
                        </span>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ol>
          </Sheet>
        </section>
      )}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="block"><span className="mb-1 block text-xs font-medium text-ink-soft">{label}</span>{children}</label>;
}
