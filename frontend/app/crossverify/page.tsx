"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, DocSummary, json } from "@/lib/api";
import { Button, Card, ErrorBox } from "@/components/ui";

interface FieldRes { field: string; a: unknown; b: unknown; match: boolean }
interface Res { summary: Record<string, number>; document_a: string; document_b: string;
  results: { invoice_number: string | null; status: string; a_invoice_id: string | null; b_invoice_id: string | null; fields: FieldRes[] }[] }

const STATUS_STYLE: Record<string, string> = { match: "bg-emerald-50 text-emerald-700", mismatch: "bg-rose-50 text-rose-700",
  missing_in_a: "bg-amber-50 text-amber-700", missing_in_b: "bg-amber-50 text-amber-700" };

export default function CrossVerifyPage() {
  const [docs, setDocs] = useState<DocSummary[]>([]);
  const [a, setA] = useState(""); const [b, setB] = useState("");
  const [res, setRes] = useState<Res | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api<{ items: DocSummary[] }>("/documents?limit=200").then((r) => setDocs(r.items.filter((d) => d.invoice_count > 0))).catch((e) => setErr(String(e)));
  }, []);

  async function run() {
    setErr(null);
    try { setRes(await api<Res>("/crossverify", json("POST", { document_a: a, document_b: b }))); } catch (e) { setErr(String(e)); }
  }

  const sel = (v: string, set: (s: string) => void) => (
    <select value={v} onChange={(e) => set(e.target.value)} className="min-w-72">
      <option value="">Select a document…</option>
      {docs.map((d) => <option key={d.id} value={d.id}>{d.filename} ({d.invoice_count} invoices)</option>)}
    </select>
  );

  return (
    <div className="space-y-4">
      <div><h1 className="text-2xl font-semibold tracking-tight">Cross-verification</h1>
        <p className="text-sm text-slate-500">Compare invoices between two documents (PDF ↔ PDF, PDF ↔ Excel/CSV). Invoices are paired by invoice number; every field is compared.</p></div>
      <div className="flex flex-wrap items-center gap-2">{sel(a, setA)}<span className="text-slate-400">vs</span>{sel(b, setB)}
        <Button onClick={run} disabled={!a || !b || a === b}>Compare</Button></div>
      <ErrorBox error={err} />
      {res && (
        <>
          <div className="flex gap-2 text-sm">{Object.entries(res.summary).map(([k, v]) => <span key={k} className={`rounded-full px-3 py-1 ${STATUS_STYLE[k]}`}>{k.replaceAll("_", " ")}: <b>{v}</b></span>)}</div>
          {res.results.map((r, i) => (
            <Card key={i} className="overflow-hidden">
              <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2">
                <b>{r.invoice_number ?? "(no number)"}</b>
                <span className={`rounded-full px-2 py-0.5 text-xs ${STATUS_STYLE[r.status]}`}>{r.status.replaceAll("_", " ")}</span>
              </div>
              {r.fields.length > 0 && (
                <table className="w-full text-sm">
                  <thead><tr className="border-b border-slate-50"><th className="px-4 py-1.5">Field</th><th>{res.document_a}</th><th>{res.document_b}</th><th /></tr></thead>
                  <tbody>{r.fields.map((f) => (
                    <tr key={f.field} className={f.match ? "" : "bg-rose-50/60"}>
                      <td className="px-4 py-1 font-mono text-xs">{f.field}</td><td>{String(f.a ?? "–")}</td><td>{String(f.b ?? "–")}</td>
                      <td className="pr-4 text-right">{f.match ? "✓" : <span className="font-semibold text-rose-600">≠</span>}</td>
                    </tr>))}</tbody>
                </table>
              )}
              {r.fields.length === 0 && <div className="px-4 py-2 text-sm text-slate-500">No counterpart found in the other document.</div>}
            </Card>
          ))}
        </>
      )}
      <p className="text-xs text-slate-400">Tip: open a result’s invoices from the <Link className="underline" href="/documents">Documents</Link> page to correct values.</p>
    </div>
  );
}
