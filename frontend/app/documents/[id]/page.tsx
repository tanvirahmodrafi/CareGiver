"use client";
import Link from "next/link";
import { use, useCallback, useEffect, useState } from "react";
import { ACTIVE, announceChange, API, api, DocDetail, fmtBytes, fmtMoney, fmtMs, humanIssue, Invoice, json, LineItem, PageText } from "@/lib/api";
import { Button, confTone, Empty, FileBadge, Icon, Notice, Sheet, StageTrack, StatusPill } from "@/components/ui";

const MONEY = new Set(["subtotal", "tax", "total", "unit_price", "amount"]);
/** DB numerics come back as "6579.4400": show 2 decimals for money, minimal digits for quantities. */
function show(k: string, v: string | null | undefined): string {
  if (v == null) return "";
  const n = Number(v);
  if (!Number.isFinite(n) || !/^-?\d+(\.\d+)?$/.test(String(v))) return String(v);
  return MONEY.has(k) ? n.toFixed(2) : String(n);
}
const FIELDS: [keyof Invoice, string][] = [
  ["invoice_number", "Invoice number"], ["invoice_date", "Invoice date"], ["supplier_name", "Supplier"],
  ["customer_name", "Customer"], ["subtotal", "Subtotal"], ["tax", "Tax"], ["total", "Total"], ["currency", "Currency"],
];
const fieldVals = (inv: Invoice) => Object.fromEntries(FIELDS.map(([k]) => [k, show(k, inv[k] as string | null)]));
const lineVals = (inv: Invoice) => inv.line_items.map((l) => ({ description: l.description, quantity: show("quantity", l.quantity),
  unit_price: show("unit_price", l.unit_price), amount: show("amount", l.amount) }));
const STAGE_NAMES: Record<string, string> = { queued: "Received", reading: "Reading", ocr_batch: "Reading pages", extracting: "Extracting",
  validating: "Checking", indexing: "Indexing for search", done: "Filed", reprocess: "Sent back for processing", upload: "Uploaded" };
/** Python list repr from the API, e.g. "[('Desk', '10.00'), ...]": count the tuples. */
const lineCount = (v: string | null) => (v ? (v.match(/\(/g) ?? []).length : 0);
function detailText(d: Record<string, unknown>) {
  return Object.entries(d)
    .filter(([, v]) => v != null && v !== "" && !(Array.isArray(v) && !v.length))
    .map(([k, v]) => {
      const val = k === "sha256" ? `${String(v).slice(0, 12)}…` : k === "size" ? fmtBytes(Number(v)) : typeof v === "object" ? JSON.stringify(v) : String(v);
      return `${k.replaceAll("_", " ")}: ${val.replaceAll("_", " ")}`;
    }).join("; ");
}
const nice = (s: string) => STAGE_NAMES[s] ?? s.replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase());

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
    } catch (e) { setErr(String(e).replace("Error: ", "")); }
  }, [id]);

  useEffect(() => { load(); }, [load]);
  const active = !!doc && ACTIVE.includes(doc.status);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [active, load]);

  async function reprocess() {
    try { await api(`/documents/${id}/reprocess`, json("POST", {})); setInvoices([]); setLoaded(false); load(); }
    catch (e) { setErr(String(e).replace("Error: ", "")); }
  }

  if (!doc) return err ? <Notice>{err}</Notice> : <div className="py-10 text-sm text-muted">Loading document…</div>;
  const fileUrl = `${API}/documents/${id}/file`;
  const previewable = doc.file_type === "pdf" || (doc.file_type === "image" && !/\.tiff?$/i.test(doc.filename));

  return (
    <div>
      <Link href="/documents" className="mb-3 inline-flex items-center gap-1 text-sm text-muted hover:text-ink">
        <Icon name="chevron" className="h-3.5 w-3.5 rotate-180" />Documents
      </Link>
      <div className="flex flex-wrap items-start justify-between gap-4 pb-6">
        <div className="flex min-w-0 items-start gap-3.5">
          <div className="pt-1"><FileBadge type={doc.file_type} name={doc.filename} /></div>
          <div className="min-w-0">
            <h1 className="break-all text-[22px] font-semibold leading-tight tracking-[-0.015em]">{doc.filename}</h1>
            <div className="tnum mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-sm text-muted">
              <StatusPill status={doc.status} />
              <span>{fmtBytes(doc.size_bytes)}</span>
              {doc.page_count != null && <span>{doc.page_count} page{doc.page_count === 1 ? "" : "s"}</span>}
              {doc.processing_ms != null && <span>Processed in {fmtMs(doc.processing_ms)}</span>}
              {doc.extractor && <span>Read by {extractorLabel(doc.extractor)}</span>}
              {doc.attempts > 1 && <span>{doc.attempts} attempts</span>}
            </div>
          </div>
        </div>
        <div className="flex gap-2">
          <a href={fileUrl} target="_blank" rel="noreferrer" className="inline-flex h-9 items-center gap-1.5 rounded-md border border-rule bg-surface px-3.5 text-sm font-medium hover:bg-paper">
            <Icon name="open" />Open original
          </a>
          <Button variant="secondary" onClick={reprocess} disabled={active}><Icon name="retry" />Process again</Button>
        </div>
      </div>

      <div className="mb-5 space-y-2">
        {active && (
          <Sheet className="px-5 py-4"><StageTrack doc={doc} /></Sheet>
        )}
        {doc.duplicate_of && <Notice tone="flag">This exact file was uploaded before. <Link className="font-medium underline" href={`/documents/${doc.duplicate_of}`}>Open the earlier copy</Link></Notice>}
        {doc.error && <Notice>{doc.error}</Notice>}
        {err && <Notice>{err}</Notice>}
      </div>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        {/* ------------------------------------------------ source */}
        <Sheet className="flex min-h-[560px] flex-col lg:sticky lg:top-6 lg:max-h-[calc(100vh-3rem)]">
          <div role="tablist" className="flex gap-1 border-b border-rule px-3 pt-2">
            {([["preview", "Original"], ["text", "Extracted text"], ["history", "Processing history"]] as const).map(([t, label]) => (
              <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
                className={`-mb-px border-b-2 px-2.5 pb-2 pt-1 text-[13px] font-medium transition-colors ${tab === t ? "border-ledger text-ink" : "border-transparent text-muted hover:text-ink"}`}>
                {label}
              </button>
            ))}
          </div>
          <div className="min-h-0 flex-1 overflow-auto">
            {tab === "preview" && (previewable
              ? doc.file_type === "pdf"
                ? <iframe title="Original document" src={fileUrl} className="h-full min-h-[70vh] w-full" />
                : <img src={fileUrl} alt={doc.filename} className="w-full" />
              : <Empty title="No preview for this file type">Use Extracted text to see what was read, or open the original.</Empty>)}
            {tab === "text" && (
              <div className="divide-y divide-rule-soft">
                {pages.map((p) => (
                  <div key={p.page_no} className="px-4 py-3">
                    <div className="mb-1.5 flex items-center gap-2 text-xs text-muted">
                      <span className="font-medium text-ink-soft">{p.label ? `Sheet ${p.label}` : `Page ${p.page_no}`}</span>
                      {p.ocr_used && <span className="tnum rounded bg-ledger-wash px-1.5 py-px text-ledger">Scanned, {p.ocr_confidence?.toFixed(0)}% confidence</span>}
                    </div>
                    <pre className="whitespace-pre-wrap font-[ui-monospace,Menlo,monospace] text-[11.5px] leading-relaxed text-ink-soft">{p.text.slice(0, 20000)}</pre>
                  </div>
                ))}
                {!pages.length && <Empty title={active ? "Still reading" : "No text"}>{active ? "Text appears here once the pages are read." : "Nothing readable was found in this file."}</Empty>}
              </div>
            )}
            {tab === "history" && (
              <ol className="px-5 py-4">
                {doc.events.map((e, i) => (
                  <li key={i} className="relative border-l border-rule pb-4 pl-5 last:pb-0">
                    <span className={`absolute -left-[5px] top-1.5 h-[9px] w-[9px] rounded-full border-2 border-surface ${e.status === "error" ? "bg-fault" : e.status === "done" || e.status === "ok" ? "bg-settled" : "bg-ledger"}`} />
                    <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
                      <span className={`font-medium ${e.status === "error" ? "text-fault" : ""}`}>{nice(e.stage)} <span className="font-normal text-muted">{e.status}</span></span>
                      <span className="tnum text-xs text-muted">{new Date(e.created_at).toLocaleTimeString()}{e.duration_ms != null ? `, ${fmtMs(e.duration_ms)}` : ""}</span>
                    </div>
                    {detailText(e.detail) && (
                      <div className="mt-0.5 break-all text-xs text-muted">
                        {detailText(e.detail)}
                      </div>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </div>
        </Sheet>

        {/* ------------------------------------------------ invoices */}
        <div className="space-y-4">
          {active && <Sheet><Empty title="Reading the document">Extracted invoices appear here when processing finishes. This page updates by itself.</Empty></Sheet>}
          {loaded && !active && invoices.length === 0 && (
            <Sheet><Empty title="No invoices found">Nothing in this document looked like an invoice. Check the extracted text, or process it again.</Empty></Sheet>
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
  const [saved, setSaved] = useState<string | null>(null);
  const [open, setOpen] = useState(index === 0 || inv.needs_review);

  useEffect(() => { setVals(fieldVals(inv)); setLines(lineVals(inv)); setLinesDirty(false); }, [inv]);

  const orig = fieldVals(inv);
  const changed = FIELDS.filter(([k]) => (vals[k] ?? "") !== orig[k]).map(([k]) => k);
  const dirty = changed.length > 0 || linesDirty;

  async function save(markReviewed: boolean) {
    setSaving(true); setErr(null); setSaved(null);
    try {
      await api(`/invoices/${inv.id}`, json("PATCH", {
        fields: Object.fromEntries(changed.map((k) => [k, vals[k] === "" ? null : vals[k]])),
        line_items: linesDirty ? lines : undefined, mark_reviewed: markReviewed, user: "web-reviewer",
      }));
      setSaved(markReviewed ? "Saved and approved." : "Corrections saved. Checks were run again.");
      onSaved(); announceChange();
    } catch (e) { setErr(String(e).replace("Error: ", "")); } finally { setSaving(false); }
  }
  const setLine = (i: number, f: keyof LineItem, v: string) => { const nl = [...lines]; nl[i] = { ...nl[i], [f]: v }; setLines(nl); setLinesDirty(true); };

  const errors = inv.issues.filter((x) => x.severity === "error");
  const warnings = inv.issues.filter((x) => x.severity === "warning");

  return (
    <section className={`overflow-hidden rounded-[12px] border bg-surface ${inv.needs_review ? "border-flag/40" : "border-rule"}`}>
      <button onClick={() => setOpen(!open)} aria-expanded={open} className="flex w-full items-center gap-4 px-5 py-4 text-left hover:bg-paper/40">
        <div className="min-w-0 flex-1">
          <div className="text-xs text-muted">Invoice {index + 1} of {count}{inv.source_ref ? `, ${inv.source_ref}` : ""}</div>
          <div className="mt-0.5 truncate text-[15px] font-semibold">
            {inv.invoice_number ?? <span className="font-normal italic text-faint">No invoice number</span>}
            <span className="font-normal text-muted"> from </span>{inv.supplier_name ?? <span className="font-normal italic text-faint">unknown supplier</span>}
          </div>
        </div>
        <div className="tnum text-right text-[15px] font-semibold">{fmtMoney(inv.total, inv.currency)}</div>
        <div className="flex items-center gap-1.5 text-xs">
          {inv.reviewed && <span className="rounded-full bg-settled-wash px-2 py-0.5 font-medium text-settled">Approved</span>}
          {errors.length > 0 && <span className="rounded-full bg-fault-wash px-2 py-0.5 font-medium text-fault">{errors.length} problem{errors.length > 1 ? "s" : ""}</span>}
          {warnings.length > 0 && <span className="rounded-full bg-flag-wash px-2 py-0.5 font-medium text-flag">{warnings.length} to check</span>}
          {!inv.issues.length && !inv.reviewed && <span className="rounded-full bg-settled-wash px-2 py-0.5 font-medium text-settled">All checks passed</span>}
        </div>
        <Icon name="chevron" className={`h-4 w-4 text-faint transition-transform ${open ? "rotate-90" : ""}`} />
      </button>

      {open && (
        <div className="border-t border-rule-soft px-5 py-5">
          {inv.issues.length > 0 && (
            <ul className="mb-5 space-y-1.5">
              {inv.issues.map((x) => (
                <li key={x.id} className={`flex gap-2.5 rounded-md px-3 py-2 text-sm ${x.severity === "error" ? "bg-fault-wash text-fault" : "bg-flag-wash text-flag"}`}>
                  <Icon name={x.severity === "error" ? "x" : "flag"} className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{humanIssue(x.message)}{x.field && <span className="opacity-70"> ({FIELDS.find(([k]) => k === x.field)?.[1] ?? x.field.replaceAll("_", " ")})</span>}</span>
                </li>
              ))}
            </ul>
          )}

          <div className="grid grid-cols-1 gap-x-4 gap-y-4 sm:grid-cols-2">
            {FIELDS.map(([k, label]) => {
              const c = vals[k] !== "" ? inv.field_confidence?.[k] : undefined;
              const bad = inv.issues.some((x) => x.field === k && x.severity === "error");
              const isChanged = changed.includes(k);
              return (
                <label key={k} className="block">
                  <span className="mb-1 flex items-center justify-between gap-2 text-xs">
                    <span className="font-medium text-ink-soft">{label}</span>
                    {c != null && (
                      <span className="tnum flex items-center gap-1.5 text-muted" title="How sure the extractor was">
                        <span className="h-1 w-10 overflow-hidden rounded-full bg-rule-soft"><span className={`block h-full ${confTone(c)}`} style={{ width: `${c * 100}%` }} /></span>
                        {Math.round(c * 100)}%
                      </span>
                    )}
                  </span>
                  <input value={vals[k]} onChange={(e) => setVals({ ...vals, [k]: e.target.value })}
                    placeholder={k === "invoice_date" ? "YYYY-MM-DD" : "Not found"}
                    className={`w-full ${MONEY.has(k as string) ? "tnum" : ""} ${bad ? "!border-fault/60" : ""} ${isChanged ? "!border-ledger !bg-ledger-wash/40" : ""}`} />
                  {inv.evidence?.[k] && <span className="mt-1 block truncate text-[11px] text-faint" title={inv.evidence[k] ?? ""}>Found as “{inv.evidence[k]}”</span>}
                </label>
              );
            })}
          </div>

          <div className="mt-6">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-semibold">Line items <span className="tnum font-normal text-muted">{lines.length}</span></h3>
              <Button variant="quiet" size="sm" onClick={() => { setLines([...lines, { description: "", quantity: null, unit_price: null, amount: null }]); setLinesDirty(true); }}>
                <Icon name="plus" className="h-3.5 w-3.5" />Add line
              </Button>
            </div>
            {lines.length > 0 ? (
              <div className="overflow-x-auto rounded-md border border-rule-soft">
                <table className="w-full min-w-[480px] text-sm">
                  <thead><tr className="bg-paper/60 text-xs text-muted">
                    <th className="px-2 py-1.5 font-medium">Description</th><th className="w-16 px-1 font-medium">Qty</th>
                    <th className="w-24 px-1 font-medium">Unit price</th><th className="w-28 px-1 font-medium">Amount</th><th className="w-8" />
                  </tr></thead>
                  <tbody>
                    {lines.map((l, i) => (
                      <tr key={i} className="border-t border-rule-soft">
                        {(["description", "quantity", "unit_price", "amount"] as const).map((f) => (
                          <td key={f} className="px-1 py-1 first:pl-2">
                            <input aria-label={`Line ${i + 1} ${f.replace("_", " ")}`} className={`w-full !border-transparent !bg-transparent hover:!border-rule focus:!border-ledger ${f !== "description" ? "tnum text-right" : ""}`}
                              placeholder={{ description: "Description", quantity: "0", unit_price: "0.00", amount: "0.00" }[f]}
                              value={l[f] ?? ""} onChange={(e) => setLine(i, f, e.target.value)} />
                          </td>
                        ))}
                        <td className="pr-1">
                          <button aria-label={`Remove line ${i + 1}`} className="grid h-7 w-7 place-items-center rounded text-faint hover:bg-fault-wash hover:text-fault"
                            onClick={() => { setLines(lines.filter((_, j) => j !== i)); setLinesDirty(true); }}><Icon name="x" className="h-3.5 w-3.5" /></button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <p className="text-sm text-muted">No line items were found.</p>}
          </div>

          <div className="mt-5 space-y-2">
            {err && <Notice>{err}</Notice>}
            {saved && !dirty && <Notice tone="settled">{saved}</Notice>}
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-rule-soft pt-4">
            <Button onClick={() => save(false)} disabled={saving || !dirty}>{saving ? "Saving…" : "Save corrections"}</Button>
            <Button variant="secondary" onClick={() => save(true)} disabled={saving || inv.reviewed && !dirty}><Icon name="check" />{dirty ? "Save and approve" : "Approve"}</Button>
            {dirty && <span className="tnum ml-1 text-xs text-ledger">{changed.length + (linesDirty ? 1 : 0)} unsaved change{changed.length + (linesDirty ? 1 : 0) > 1 ? "s" : ""}</span>}
          </div>

          {inv.corrections.length > 0 && (
            <details className="mt-4 text-sm">
              <summary className="cursor-pointer text-muted hover:text-ink">Correction history ({inv.corrections.length})</summary>
              <ul className="mt-2 space-y-1 text-xs text-muted">
                {inv.corrections.map((c, i) => (
                  <li key={i} className="tnum">
                    {c.field === "line_items" ? (
                      <><span className="text-ink-soft">Line items</span> edited, {lineCount(c.old_value)} line{lineCount(c.old_value) === 1 ? "" : "s"} before and <span className="text-ink">{lineCount(c.new_value)} after</span></>
                    ) : (
                      <><span className="text-ink-soft">{FIELDS.find(([k]) => k === c.field)?.[1] ?? c.field.replaceAll("_", " ")}</span> changed from{" "}
                        <s>{c.old_value ?? "empty"}</s> to <span className="text-ink">{c.new_value ?? "empty"}</span></>
                    )}
                    {c.user && ` by ${c.user}`}, {new Date(c.created_at).toLocaleString()}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </section>
  );
}

const EXTRACTOR_NAMES: Record<string, string> = { llm: "AI (OpenRouter)", rules: "rule-based extractor", columns: "column mapper" };
function extractorLabel(x: string) {
  return x.split("+").map((p) => EXTRACTOR_NAMES[p] ?? p).join(" + ");
}
