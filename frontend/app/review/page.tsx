"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, fmtMoney, humanIssue } from "@/lib/api";
import { Empty, Icon, Notice, PageHeader, Sheet } from "@/components/ui";

interface Item { invoice_id: string; document_id: string; filename: string; invoice_number: string | null; supplier_name: string | null;
  total: string | null; currency: string | null; issues: { rule: string; severity: string; field: string | null; message: string }[] }

export default function ReviewPage() {
  const [items, setItems] = useState<Item[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api<Item[]>("/review-queue?limit=200").then(setItems).catch((e) => setErr(String(e).replace("Error: ", ""))); }, []);
  const problems = items?.reduce((n, it) => n + it.issues.length, 0) ?? 0;

  return (
    <div>
      <PageHeader title="Review"
        lede={items?.length
          ? <span className="tnum">{items.length} invoice{items.length > 1 ? "s" : ""} with {problems} open finding{problems === 1 ? "" : "s"}. Open one to correct the values and approve it.</span>
          : "Invoices that failed a check or were read with low confidence wait here for a person."} />
      {err && <div className="mb-3"><Notice>{err}</Notice></div>}
      <Sheet>
        {items === null && !err && <div className="px-5 py-10 text-sm text-muted">Loading…</div>}
        {items?.length === 0 && <Empty title="Nothing waiting for review">Every extracted invoice passed its checks or has been approved.</Empty>}
        <ul>
          {items?.map((it) => {
            const errs = it.issues.filter((x) => x.severity === "error").length;
            return (
              <li key={it.invoice_id} className="border-b border-rule-soft last:border-0">
                <Link href={`/documents/${it.document_id}`} className="group grid grid-cols-1 gap-3 px-5 py-4 hover:bg-paper/50 md:grid-cols-[minmax(0,1fr)_9rem_minmax(0,1.6fr)_1rem] md:gap-6">
                  <div className="min-w-0">
                    <div className="truncate font-medium group-hover:text-ledger">{it.invoice_number ?? <span className="italic text-faint">No invoice number</span>}</div>
                    <div className="truncate text-sm text-muted">{it.supplier_name ?? "Unknown supplier"}</div>
                    <div className="truncate text-xs text-faint">{it.filename}</div>
                  </div>
                  <div className="tnum font-medium md:text-right">{fmtMoney(it.total, it.currency)}</div>
                  <ul className="space-y-1">
                    {it.issues.slice(0, 3).map((x, i) => (
                      <li key={i} className={`flex gap-2 text-sm ${x.severity === "error" ? "text-fault" : "text-flag"}`}>
                        <span className={`mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full ${x.severity === "error" ? "bg-fault" : "bg-flag"}`} />{humanIssue(x.message)}
                      </li>
                    ))}
                    {it.issues.length > 3 && <li className="pl-3.5 text-xs text-muted">and {it.issues.length - 3} more</li>}
                    {!it.issues.length && <li className="text-sm text-flag">Low-confidence fields</li>}
                  </ul>
                  <Icon name="chevron" className="hidden h-4 w-4 self-center text-faint group-hover:text-ledger md:block" />
                  <span className="sr-only">{errs} problems</span>
                </Link>
              </li>
            );
          })}
        </ul>
      </Sheet>
    </div>
  );
}
