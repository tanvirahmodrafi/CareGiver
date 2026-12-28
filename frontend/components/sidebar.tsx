"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Icon } from "@/components/ui";

const NAV = [
  { href: "/", label: "Intake", icon: "inbox" },
  { href: "/documents", label: "Documents", icon: "docs" },
  { href: "/review", label: "Review", icon: "flag", badge: true },
  { href: "/search", label: "Search", icon: "search" },
  { href: "/crossverify", label: "Cross-check", icon: "compare" },
];

export function Sidebar() {
  const path = usePathname();
  const [review, setReview] = useState<number | null>(null);
  useEffect(() => {
    const load = () => api<{ invoices_needing_review: number }>("/stats").then((s) => setReview(s.invoices_needing_review)).catch(() => {});
    load();
    // Refresh on navigation, when a page reports a change, and every few seconds while open.
    const t = setInterval(load, 4000);
    window.addEventListener("docintel:changed", load);
    return () => { clearInterval(t); window.removeEventListener("docintel:changed", load); };
  }, [path]);
  const active = (h: string) => (h === "/" ? path === "/" : path.startsWith(h));

  return (
    <aside className="border-rule md:sticky md:top-0 md:h-dvh md:w-[232px] md:shrink-0 md:border-r">
      <div className="flex items-center gap-4 px-4 py-3 md:block md:px-5 md:py-6">
        <Link href="/" className="flex items-center gap-2.5 font-semibold tracking-[-0.01em]">
          <Mark />
          <span className="text-[17px]">DocIntel</span>
        </Link>
        <nav className="no-scrollbar -m-1 flex flex-1 gap-0.5 overflow-x-auto p-1 md:mt-7 md:flex-col md:overflow-visible" aria-label="Main">
          {NAV.map((n) => (
            <Link key={n.href} href={n.href} aria-current={active(n.href) ? "page" : undefined}
              className={`group flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm transition-colors ${active(n.href)
                ? "bg-surface font-medium text-ink shadow-[0_0_0_1px_var(--color-rule)]" : "text-ink-soft hover:bg-rule-soft hover:text-ink"}`}>
              <Icon name={n.icon} className={`h-[17px] w-[17px] ${active(n.href) ? "text-ledger" : "text-muted group-hover:text-ink-soft"}`} />
              <span className="whitespace-nowrap">{n.label}</span>
              {n.badge && review != null && review > 0 && (
                <span className="tnum ml-auto rounded-full bg-flag-wash px-1.5 text-xs font-semibold text-flag" aria-label={`${review} invoices need review`}>{review}</span>
              )}
            </Link>
          ))}
        </nav>
      </div>
      <div className="hidden px-5 text-xs leading-relaxed text-faint md:absolute md:bottom-6 md:block md:w-[232px]">
        Invoices, receipts and statements: read, checked and filed.
      </div>
    </aside>
  );
}

/** Brand mark: a sheet with three ruled lines, the last one ticked. */
function Mark() {
  return (
    <svg viewBox="0 0 28 28" className="h-7 w-7" aria-hidden>
      <rect x="1" y="1" width="26" height="26" rx="6" fill="var(--color-ledger)" />
      <path d="M8 9.5h12M8 14h12M8 18.5h6" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" opacity="0.92" />
      <path d="m16.5 18.6 1.7 1.7 3.3-3.6" stroke="#9fd8b9" strokeWidth="1.9" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
