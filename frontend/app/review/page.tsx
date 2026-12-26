"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, fmtMoney } from "@/lib/api";
import { Card, ErrorBox } from "@/components/ui";

interface Item { invoice_id: string; document_id: string; filename: string; invoice_number: string | null; supplier_name: string | null;
  total: string | null; currency: string | null; issues: { rule: string; severity: string; field: string | null; message: string }[] }

export default function ReviewPage() {
  const [items, setItems] = useState<Item[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api<Item[]>("/review-queue?limit=200").then(setItems).catch((e) => setErr(String(e))); }, []);
  return (
    <div className="space-y-4">
      <div><h1 className="text-2xl font-semibold tracking-tight">Review queue</h1>
        <p className="text-sm text-slate-500">Invoices with validation errors, duplicates or low-confidence fields. Open one to correct and approve it.</p></div>
      <ErrorBox error={err} />
      <Card>
        <table className="w-full text-sm">
          <thead><tr className="border-b border-slate-100"><th className="px-4 py-2">Invoice</th><th>Supplier</th><th>Total</th><th>Issues</th></tr></thead>
          <tbody>
            {items?.map((it) => (
              <tr key={it.invoice_id} className="border-b border-slate-50 align-top hover:bg-slate-50/60">
                <td className="px-4 py-2"><Link className="font-medium hover:underline" href={`/documents/${it.document_id}`}>{it.invoice_number ?? "(no number)"}</Link>
                  <div className="text-xs text-slate-400">{it.filename}</div></td>
                <td>{it.supplier_name ?? "–"}</td>
                <td className="whitespace-nowrap">{fmtMoney(it.total, it.currency)}</td>
                <td className="py-2"><ul className="space-y-0.5">{it.issues.map((x, i) => (
                  <li key={i} className={`text-xs ${x.severity === "error" ? "text-rose-700" : "text-amber-700"}`}><b className="font-mono">{x.rule}</b> {x.message}</li>
                ))}</ul></td>
              </tr>
            ))}
            {items && !items.length && <tr><td colSpan={4} className="px-4 py-8 text-center text-slate-400">Nothing to review 🎉</td></tr>}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
