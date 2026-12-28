"use client";
import { useEffect, useState } from "react";
import { api, DocSummary, json } from "@/lib/api";
import { Button, Icon, Notice, PageHeader, Sheet } from "@/components/ui";

interface FieldRes { field: string; a: unknown; b: unknown; match: boolean }
interface Res { summary: Record<string, number>; document_a: string; document_b: string;
  results: { invoice_number: string | null; status: string; a_invoice_id: string | null; b_invoice_id: string | null; fields: FieldRes[] }[] }

const LABEL: Record<string, string> = { match: "Match", mismatch: "Different", missing_in_a: "Only in second", missing_in_b: "Only in first" };
const TONE: Record<string, string> = { match: "bg-settled-wash text-settled", mismatch: "bg-fault-wash text-fault",
  missing_in_a: "bg-flag-wash text-flag", missing_in_b: "bg-flag-wash text-flag" };
const MONEY = new Set(["subtotal", "tax", "total"]);
function val(field: string, v: unknown) {
  if (v == null || v === "") return <span className="text-faint">empty</span>;
  const n = Number(v);
  return MONEY.has(field) && Number.isFinite(n) ? n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : String(v);
}

export default function CrossVerifyPage() {
  const [docs, setDocs] = useState<DocSummary[]>([]);
  const [a, setA] = useState(""); const [b, setB] = useState("");
  const [res, setRes] = useState<Res | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ items: DocSummary[] }>("/documents?limit=200").then((r) => setDocs(r.items.filter((d) => d.invoice_count > 0))).catch((e) => setErr(String(e).replace("Error: ", "")));
  }, []);

  async function run() {
    setErr(null); setBusy(true);
    try { setRes(await api<Res>("/crossverify", json("POST", { document_a: a, document_b: b }))); }
    catch (e) { setErr(String(e).replace("Error: ", "")); } finally { setBusy(false); }
  }

  const sel = (label: string, v: string, set: (s: string) => void) => (
    <label className="block min-w-0 flex-1">
      <span className="mb-1 block text-xs font-medium text-ink-soft">{label}</span>
      <select value={v} onChange={(e) => { set(e.target.value); setRes(null); }} className="w-full">
        <option value="">Choose a document</option>
        {docs.map((d) => <option key={d.id} value={d.id}>{d.filename} ({d.invoice_count} invoice{d.invoice_count > 1 ? "s" : ""})</option>)}
      </select>
    </label>
  );

  return (
    <div>
      <PageHeader title="Cross-check"
        lede="Compare the invoices in two documents, for example a supplier statement against your export. Invoices are paired by number and every field is compared." />
      <div className="flex flex-wrap items-end gap-3 rounded-[12px] border border-rule bg-surface p-4">
        {sel("First document", a, setA)}
        {sel("Second document", b, setB)}
        <Button onClick={run} disabled={!a || !b || a === b || busy}><Icon name="compare" />{busy ? "Comparing…" : "Compare"}</Button>
      </div>
      {a && a === b && <p className="mt-2 text-sm text-flag">Choose two different documents.</p>}
      {err && <div className="mt-3"><Notice>{err}</Notice></div>}

      {res && (
        <section className="mt-8">
          <div className="tnum mb-4 flex flex-wrap gap-2 text-sm">
            {Object.entries(res.summary).map(([k, v]) => (
              <span key={k} className={`rounded-full px-3 py-1 ${v ? TONE[k] : "bg-rule-soft text-muted"}`}>{LABEL[k] ?? k}: <b className="font-semibold">{v}</b></span>
            ))}
          </div>
          <div className="space-y-3">
            {res.results.map((r, i) => (
              <Sheet key={i}>
                <div className="flex items-center justify-between border-b border-rule-soft px-5 py-3">
                  <span className="font-semibold">{r.invoice_number ?? <span className="italic text-faint">No invoice number</span>}</span>
                  <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${TONE[r.status]}`}>{LABEL[r.status] ?? r.status}</span>
                </div>
                {r.fields.length > 0 ? (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[520px] table-fixed text-left text-sm">
                      <thead><tr className="text-xs text-muted">
                        <th className="w-40 px-5 py-2 font-medium">Field</th>
                        <th className="px-2 py-2 font-medium"><span className="block max-w-[28ch] truncate">{res.document_a}</span></th>
                        <th className="px-2 py-2 font-medium"><span className="block max-w-[28ch] truncate">{res.document_b}</span></th>
                        <th className="w-20" />
                      </tr></thead>
                      <tbody>{r.fields.map((f) => (
                        <tr key={f.field} className={`border-t border-rule-soft ${f.match ? "" : "bg-fault-wash/60"}`}>
                          <td className="px-5 py-1.5 text-ink-soft">{f.field.replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase())}</td>
                          <td className="tnum truncate px-2">{val(f.field, f.a)}</td><td className="tnum truncate px-2">{val(f.field, f.b)}</td>
                          <td className="pr-5 text-right">{f.match
                            ? <Icon name="check" className="ml-auto h-4 w-4 text-settled" />
                            : <span className="text-xs font-semibold text-fault">Differs</span>}</td>
                        </tr>))}</tbody>
                    </table>
                  </div>
                ) : <div className="px-5 py-3 text-sm text-muted">No invoice with this number in the {r.status === "missing_in_a" ? "first" : "second"} document.</div>}
              </Sheet>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
