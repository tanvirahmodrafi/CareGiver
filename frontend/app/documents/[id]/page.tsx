"use client";
import { use, useCallback, useEffect, useState } from "react";
import { ACTIVE, API, api, DocDetail, fmtMoney, fmtMs, Invoice, json, LineItem, PageText } from "@/lib/api";
import { Button, Card, confColor, ErrorBox, Progress, StatusBadge } from "@/components/ui";

const MONEY = new Set(["subtotal", "tax", "total", "unit_price", "amount"]);
/** DB numerics come back as "6579.4400": show 2 decimals for money, minimal digits for quantities. */
function show(k: string, v: string | null | undefined): string {
  if (v == null) return "";
  const n = Number(v);
  if (!Number.isFinite(n) || !/^-?\d+(\.\d+)?$/.test(String(v))) return String(v);
  return MONEY.has(k) ? n.toFixed(2) : String(n);
}
const fieldVals = (inv: Invoice) => Object.fromEntries(FIELDS.map(([k]) => [k, show(k, inv[k] as string | null)]));
const lineVals = (inv: Invoice) => inv.line_items.map((l) => ({ description: l.description, quantity: show("quantity", l.quantity),
  unit_price: show("unit_price", l.unit_price), amount: show("amount", l.amount) }));

const FIELDS: [keyof Invoice, string][] = [
  ["invoice_number", "Invoice number"], ["invoice_date", "Invoice date"], ["supplier_name", "Supplier"],
  ["customer_name", "Customer"], ["subtotal", "Subtotal"], ["tax", "Tax"], ["total", "Total"], ["currency", "Currency"],
];

export default function DocumentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [pages, setPages] = useState<PageText[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [tab, setTab] = useState<"preview" | "text" | "history">("preview");
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const d = await api<DocDetail>(`/documents/${id}`);
      setDoc(d);
      if (!ACTIVE.includes(d.status)) {
        const [r, p] = await Promise.all([
          api<{ invoices: Invoice[] }>(`/documents/${id}/results`),
          api<PageText[]>(`/documents/${id}/pages?limit=100`),
        ]);
        setInvoices(r.invoices); setPages(p); setLoaded(true);
      }
    } catch (e) { setErr(String(e)); }
  }, [id]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!doc || !ACTIVE.includes(doc.status)) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [doc, load]);

  async function reprocess() {
    try { await api(`/documents/${id}/reprocess`, json("POST", {})); setInvoices([]); load(); } catch (e) { setErr(String(e)); }
  }

  if (!doc) return <div className="text-slate-400">{err ?? "Loading…"}</div>;
  const fileUrl = `${API}/documents/${id}/file`;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">{doc.filename}</h1>
          <div className="mt-1 flex flex-wrap items-center gap-3 text-sm text-slate-500">
            <StatusBadge status={doc.status} />
            <span className="uppercase">{doc.file_type}</span>
            {doc.page_count != null && <span>{doc.page_count} page{doc.page_count === 1 ? "" : "s"}</span>}
            <span>extractor: {doc.extractor ?? "–"}</span>
            <span>time: {fmtMs(doc.processing_ms)}</span>
            <span>attempts: {doc.attempts}</span>
            {doc.duplicate_of && <a className="text-amber-700 underline" href={`/documents/${doc.duplicate_of}`}>identical file uploaded before</a>}
          </div>
        </div>
        <div className="flex gap-2">
          <a href={fileUrl} target="_blank" rel="noreferrer"><Button variant="ghost">Open original</Button></a>
          <Button variant="ghost" onClick={reprocess} disabled={ACTIVE.includes(doc.status)}>↻ Reprocess</Button>
        </div>
      </div>

      {ACTIVE.includes(doc.status) && (
        <Card className="p-4"><div className="mb-1 text-sm">{doc.stage ?? "queued"}{doc.page_count ? ` · ${doc.pages_done}/${doc.page_count} pages read` : ""}</div><Progress value={doc.progress} /></Card>
      )}
      {doc.error && <ErrorBox error={doc.error} />}
      <ErrorBox error={err} />

      <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <Card className="flex min-h-[600px] flex-col overflow-hidden">
          <div className="flex gap-1 border-b border-slate-100 p-2 text-sm">
            {(["preview", "text", "history"] as const).map((t) => (
              <button key={t} onClick={() => setTab(t)} className={`rounded-md px-3 py-1 capitalize ${tab === t ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"}`}>{t === "text" ? "Extracted text" : t}</button>
            ))}
          </div>
          <div className="flex-1 overflow-auto">
            {tab === "preview" && (doc.file_type === "pdf"
              ? <iframe title="preview" src={fileUrl} className="h-[75vh] w-full" />
              : doc.file_type === "image" && !doc.filename.match(/\.tiff?$/i)
                ? <img src={fileUrl} alt={doc.filename} className="w-full" />
                : <div className="p-4 text-sm text-slate-500">No inline preview for this file type. See “Extracted text”.</div>)}
            {tab === "text" && (
              <div className="divide-y divide-slate-100">
                {pages.map((p) => (
                  <div key={p.page_no} className="p-3">
                    <div className="mb-1 flex gap-2 text-xs text-slate-500">
                      <b>{p.label ? `Sheet ${p.label}` : `Page ${p.page_no}`}</b>
                      {p.ocr_used && <span className="rounded bg-violet-50 px-1.5 text-violet-700">OCR {p.ocr_confidence?.toFixed(0)}%</span>}
                    </div>
                    <pre className="whitespace-pre-wrap font-mono text-xs leading-relaxed text-slate-700">{p.text.slice(0, 20000)}</pre>
                  </div>
                ))}
                {!pages.length && <div className="p-4 text-sm text-slate-400">No text yet.</div>}
              </div>
            )}
            {tab === "history" && (
              <table className="w-full text-xs">
                <thead><tr className="border-b"><th className="px-3 py-2">Time</th><th>Stage</th><th>Status</th><th>Duration</th><th>Detail</th></tr></thead>
                <tbody>
                  {doc.events.map((e, i) => (
                    <tr key={i} className="border-b border-slate-50 align-top">
                      <td className="px-3 py-1.5 whitespace-nowrap text-slate-500">{new Date(e.created_at).toLocaleTimeString()}</td>
                      <td>{e.stage}</td>
                      <td className={e.status === "error" ? "text-rose-600" : ""}>{e.status}</td>
                      <td>{fmtMs(e.duration_ms)}</td>
                      <td className="max-w-xs break-all font-mono text-[10px] text-slate-500">{Object.keys(e.detail).length ? JSON.stringify(e.detail) : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Card>

        <div className="space-y-4">
          {loaded && !ACTIVE.includes(doc.status) && invoices.length === 0 && (
            <Card className="p-6 text-sm text-slate-500">No invoices were extracted from this document.</Card>
          )}
          {invoices.map((inv, i) => <InvoiceEditor key={inv.id} inv={inv} index={i} count={invoices.length} onSaved={load} />)}
        </div>
      </div>
    </div>
  );
}

function InvoiceEditor({ inv, index, count, onSaved }: { inv: Invoice; index: number; count: number; onSaved: () => void }) {
  const [vals, setVals] = useState<Record<string, string>>(() => fieldVals(inv));
  const [lines, setLines] = useState<LineItem[]>(() => lineVals(inv));
  const [linesDirty, setLinesDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(index === 0 || inv.needs_review);

  useEffect(() => {
    setVals(fieldVals(inv));
    setLines(lineVals(inv)); setLinesDirty(false);
  }, [inv]);

  const orig = fieldVals(inv);
  const changed = FIELDS.filter(([k]) => (vals[k] ?? "") !== orig[k]).map(([k]) => k);
  const issuesFor = (f: string) => inv.issues.filter((x) => x.field === f);

  async function save(markReviewed: boolean) {
    setSaving(true); setErr(null);
    try {
      await api(`/invoices/${inv.id}`, json("PATCH", {
        fields: Object.fromEntries(changed.map((k) => [k, vals[k] === "" ? null : vals[k]])),
        line_items: linesDirty ? lines : undefined, mark_reviewed: markReviewed, user: "web-reviewer",
      }));
      onSaved();
    } catch (e) { setErr(String(e)); } finally { setSaving(false); }
  }

  const errors = inv.issues.filter((x) => x.severity === "error");
  const warnings = inv.issues.filter((x) => x.severity === "warning");

  return (
    <Card className={inv.needs_review ? "ring-1 ring-amber-300" : ""}>
      <button onClick={() => setOpen(!open)} className="flex w-full items-center justify-between px-4 py-3 text-left">
        <div>
          <div className="text-xs text-slate-500">Invoice {index + 1} of {count}{inv.source_ref ? ` · ${inv.source_ref}` : ""}</div>
          <div className="font-semibold">{inv.invoice_number ?? <i className="text-slate-400">no number</i>} · {inv.supplier_name ?? "unknown supplier"} · {fmtMoney(inv.total, inv.currency)}</div>
        </div>
        <div className="flex items-center gap-2 text-xs">
          {inv.reviewed && <span className="rounded-full bg-teal-50 px-2 py-0.5 text-teal-700">reviewed</span>}
          {errors.length > 0 && <span className="rounded-full bg-rose-50 px-2 py-0.5 text-rose-700">{errors.length} error{errors.length > 1 ? "s" : ""}</span>}
          {warnings.length > 0 && <span className="rounded-full bg-amber-50 px-2 py-0.5 text-amber-700">{warnings.length} warning{warnings.length > 1 ? "s" : ""}</span>}
          <span className="text-slate-400">{open ? "▾" : "▸"}</span>
        </div>
      </button>
      {open && (
        <div className="space-y-4 border-t border-slate-100 px-4 py-4">
          {inv.issues.length > 0 && (
            <ul className="space-y-1 text-sm">
              {inv.issues.map((x) => (
                <li key={x.id} className={`rounded-md px-2 py-1 ${x.severity === "error" ? "bg-rose-50 text-rose-800" : "bg-amber-50 text-amber-800"}`}>
                  <b className="font-mono text-xs">{x.rule}</b> {x.message}
                </li>
              ))}
            </ul>
          )}
          <div className="grid grid-cols-2 gap-3">
            {FIELDS.map(([k, label]) => {
              const c = inv.field_confidence?.[k];
              const fieldIssues = issuesFor(k);
              return (
                <label key={k} className="block text-sm">
                  <span className="flex justify-between text-xs text-slate-500">
                    {label}
                    {c != null && vals[k] !== "" && <span title="extraction confidence">{Math.round(c * 100)}%</span>}
                  </span>
                  <input value={vals[k]} onChange={(e) => setVals({ ...vals, [k]: e.target.value })}
                    placeholder={k === "invoice_date" ? "YYYY-MM-DD" : "missing"}
                    className={`mt-0.5 w-full border ${confColor(vals[k] !== "" ? c : undefined)} ${fieldIssues.some((x) => x.severity === "error") ? "ring-2 ring-rose-200" : ""} ${changed.includes(k) ? "bg-sky-50" : ""}`} />
                  {inv.evidence?.[k] && <span className="mt-0.5 block truncate font-mono text-[10px] text-slate-400" title={inv.evidence[k] ?? ""}>“{inv.evidence[k]}”</span>}
                </label>
              );
            })}
          </div>

          <div>
            <div className="mb-1 flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-slate-500">
              Line items ({lines.length})
              <button className="normal-case text-sky-700 hover:underline" onClick={() => { setLines([...lines, { description: "", quantity: null, unit_price: null, amount: null }]); setLinesDirty(true); }}>+ add line</button>
            </div>
            <table className="w-full text-sm">
              <thead><tr><th>Description</th><th className="w-16">Qty</th><th className="w-24">Unit</th><th className="w-28">Amount</th><th className="w-6" /></tr></thead>
              <tbody>
                {lines.map((l, i) => (
                  <tr key={i}>
                    {(["description", "quantity", "unit_price", "amount"] as const).map((f) => (
                      <td key={f} className="py-0.5 pr-1"><input className="w-full" value={l[f] ?? ""} onChange={(e) => {
                        const nl = [...lines]; nl[i] = { ...nl[i], [f]: e.target.value }; setLines(nl); setLinesDirty(true);
                      }} /></td>
                    ))}
                    <td><button className="text-slate-400 hover:text-rose-600" onClick={() => { setLines(lines.filter((_, j) => j !== i)); setLinesDirty(true); }}>✕</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <ErrorBox error={err} />
          <div className="flex items-center gap-2">
            <Button onClick={() => save(false)} disabled={saving || (!changed.length && !linesDirty)}>Save corrections</Button>
            <Button variant="ghost" onClick={() => save(true)} disabled={saving}>✓ Save & mark reviewed</Button>
            {(changed.length > 0 || linesDirty) && <span className="text-xs text-sky-700">{changed.length + (linesDirty ? 1 : 0)} unsaved change(s)</span>}
          </div>

          {inv.corrections.length > 0 && (
            <details className="text-xs text-slate-500">
              <summary className="cursor-pointer">Correction history ({inv.corrections.length})</summary>
              <ul className="mt-1 space-y-0.5">
                {inv.corrections.map((c, i) => (
                  <li key={i}>{new Date(c.created_at).toLocaleString()} · <b>{c.field}</b>: <s>{c.old_value ?? "∅"}</s> → {c.new_value ?? "∅"} {c.user && `(${c.user})`}</li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </Card>
  );
}
