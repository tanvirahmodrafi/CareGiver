"use client";
import Link from "next/link";
import type { DocStatus, DocSummary } from "@/lib/api";

/* ---------------------------------------------------------------- status */

const STATUS: Record<DocStatus, { label: string; cls: string; dot: string }> = {
  queued: { label: "Waiting", cls: "bg-rule-soft text-ink-soft", dot: "bg-faint" },
  processing: { label: "Processing", cls: "bg-ledger-wash text-ledger", dot: "bg-ledger animate-pulse motion-reduce:animate-none" },
  extracted: { label: "Ready", cls: "bg-settled-wash text-settled", dot: "bg-settled" },
  needs_review: { label: "Needs review", cls: "bg-flag-wash text-flag", dot: "bg-flag" },
  approved: { label: "Approved", cls: "bg-settled-wash text-settled", dot: "bg-settled" },
  failed: { label: "Failed", cls: "bg-fault-wash text-fault", dot: "bg-fault" },
};

export function StatusPill({ status }: { status: DocStatus }) {
  const s = STATUS[status];
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium ${s.cls}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${s.dot}`} aria-hidden />
      {status === "approved" ? <>{s.label}<Icon name="check" className="h-3 w-3" /></> : s.label}
    </span>
  );
}

/* ---------------------------------------------------------------- stage track */

export const STAGES = ["Received", "Reading", "Extracting", "Checking", "Filed"] as const;

/** Where a document is in the pipeline: index of the current stage, and how far through it (0..1). */
export function stageOf(d: Pick<DocSummary, "status" | "stage" | "pages_done" | "page_count">): { idx: number; frac: number; failed: boolean } {
  const failed = d.status === "failed";
  if (["extracted", "needs_review", "approved"].includes(d.status)) return { idx: 4, frac: 1, failed };
  const st = d.stage ?? "";
  if (st === "reading") return { idx: 1, frac: d.page_count ? d.pages_done / d.page_count : 0, failed };
  if (st === "extracting") return { idx: 2, frac: 0.5, failed };
  if (st === "validating" || st === "indexing") return { idx: 3, frac: 0.5, failed };
  if (st === "done") return { idx: 4, frac: 1, failed };
  return { idx: 0, frac: failed ? 1 : 0.5, failed };
}

export function StageTrack({ doc, compact = false }: { doc: DocSummary; compact?: boolean }) {
  const { idx, frac, failed } = stageOf(doc);
  const live = doc.status === "processing" || doc.status === "queued";
  const label = failed ? `Stopped at ${STAGES[idx].toLowerCase()}` : idx === 4 ? "Filed" : doc.stage === "indexing" ? "Indexing for search" : STAGES[idx];
  return (
    <div className="min-w-0">
      <div className={`flex gap-[3px] ${idx === 4 && !live ? "opacity-60" : ""}`} role="progressbar" aria-label={`Processing stage: ${label}`}
        aria-valuemin={0} aria-valuemax={5} aria-valuenow={idx + (idx === 4 ? 1 : frac)}>
        {STAGES.map((s, i) => {
          const done = i < idx || (i === 4 && idx === 4);
          const cur = i === idx && !done;
          const color = failed && i === idx ? "bg-fault" : doc.status === "needs_review" && done ? "bg-flag" : "bg-ledger";
          const fill = done ? 1 : cur ? (failed ? 1 : Math.max(frac, 0.12)) : 0;
          return (
            <div key={s} title={s} className={`relative overflow-hidden rounded-[2px] bg-rule-soft ${compact ? "h-1.5" : "h-2"} flex-1`}>
              <div className={`absolute inset-y-0 left-0 ${color} transition-[width] duration-500 ease-out`} style={{ width: `${fill * 100}%` }} />
              {cur && live && <div className="seg-live absolute inset-0" />}
            </div>
          );
        })}
      </div>
      {!compact && (
        <div className="mt-1.5 flex justify-between gap-2 text-xs text-muted">
          <span className={failed ? "text-fault" : idx === 4 ? "text-ink-soft" : "text-ledger"}>{label}</span>
          {doc.page_count != null && idx <= 1 && !failed && (
            <span className="tnum">{doc.pages_done} of {doc.page_count} page{doc.page_count === 1 ? "" : "s"} read</span>
          )}
        </div>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- controls */

type BtnProps = React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "quiet"; size?: "sm" | "md" };
export function Button({ children, variant = "primary", size = "md", className = "", ...p }: BtnProps) {
  const v = {
    primary: "bg-ledger text-white shadow-[inset_0_-1px_0_rgba(0,0,0,0.18)] hover:bg-ledger-deep disabled:bg-[#9fb0c8]",
    secondary: "border border-rule bg-surface text-ink hover:border-[#c6cfc2] hover:bg-paper disabled:text-faint",
    quiet: "text-ledger hover:bg-ledger-wash disabled:text-faint",
  }[variant];
  const s = size === "sm" ? "h-8 px-3 text-[13px]" : "h-9 px-3.5 text-sm";
  return (
    <button {...p} className={`inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md font-medium transition-colors disabled:cursor-not-allowed ${s} ${v} ${className}`}>
      {children}
    </button>
  );
}

export function Notice({ tone = "fault", children }: { tone?: "fault" | "flag" | "ledger" | "settled"; children: React.ReactNode }) {
  if (!children) return null;
  const t = { fault: "border-fault/25 bg-fault-wash text-fault", flag: "border-flag/25 bg-flag-wash text-flag",
    ledger: "border-ledger/20 bg-ledger-wash text-ledger", settled: "border-settled/25 bg-settled-wash text-settled" }[tone];
  return <div role={tone === "fault" ? "alert" : "status"} className={`rounded-md border px-3 py-2 text-sm ${t}`}>{children}</div>;
}

export function PageHeader({ title, lede, actions }: { title: string; lede?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4 pb-6">
      <div className="min-w-0">
        <h1 className="text-[26px] font-semibold leading-tight tracking-[-0.015em]">{title}</h1>
        {lede && <div className="mt-1.5 max-w-[68ch] text-[15px] leading-relaxed text-muted">{lede}</div>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

/** Ruled container: the ledger sheet that tables sit on. */
export function Sheet({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <div className={`overflow-hidden rounded-[10px] border border-rule bg-surface ${className}`}>{children}</div>;
}

export function DocLink({ id, name }: { id: string; name: string }) {
  return <Link href={`/documents/${id}`} className="font-medium text-ink decoration-ledger/40 underline-offset-2 hover:text-ledger hover:underline">{name}</Link>;
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="px-6 py-14 text-center">
      <div className="text-[15px] font-medium text-ink-soft">{title}</div>
      {children && <div className="mx-auto mt-1 max-w-[52ch] text-sm text-muted">{children}</div>}
    </div>
  );
}

export function FileBadge({ type, name }: { type: string; name?: string }) {
  const ext = (name?.split(".").pop() ?? type).toLowerCase();
  const label = ext === "jpeg" ? "jpg" : ext === "tif" ? "tiff" : ext;
  return (
    <span className="inline-grid h-8 w-7 shrink-0 place-items-end rounded-[3px] border border-rule bg-surface pb-1 text-[8.5px] font-semibold text-muted shadow-[2px_2px_0_var(--color-rule-soft)]">
      <span className="w-full text-center">{label}</span>
    </span>
  );
}

/* ---------------------------------------------------------------- icons (stroke, 1.6) */

const PATHS: Record<string, React.ReactNode> = {
  inbox: <><path d="M3 13h5l1.5 2.5h5L16 13h5" /><path d="M5.5 5h13L21 13v6H3v-6z" /></>,
  docs: <><path d="M7 3h7l5 5v13H7z" /><path d="M14 3v5h5" /><path d="M10 13h6M10 17h6" /></>,
  flag: <><path d="M5 21V4" /><path d="M5 4h11l-2 4 2 4H5" /></>,
  search: <><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4.2-4.2" /></>,
  compare: <><path d="M8 4v16M16 4v16" /><path d="M4 8h4M16 16h4M4 14h4M16 10h4" /></>,
  upload: <><path d="M12 15V4" /><path d="m7.5 8.5 4.5-4.5 4.5 4.5" /><path d="M4 15v4h16v-4" /></>,
  check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  x: <path d="M6 6l12 12M18 6 6 18" />,
  retry: <><path d="M4 12a8 8 0 0 1 14-5.3L20 9" /><path d="M20 4v5h-5" /><path d="M20 12a8 8 0 0 1-14 5.3L4 15" /><path d="M4 20v-5h5" /></>,
  open: <><path d="M14 4h6v6" /><path d="M20 4 11 13" /><path d="M18 14v6H4V6h6" /></>,
  chevron: <path d="m9 6 6 6-6 6" />,
  plus: <path d="M12 5v14M5 12h14" />,
};
export function Icon({ name, className = "h-4 w-4" }: { name: keyof typeof PATHS | string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      {PATHS[name]}
    </svg>
  );
}

export function confTone(c: number | undefined): string {
  if (c == null) return "bg-rule";
  if (c >= 0.85) return "bg-settled";
  if (c >= 0.6) return "bg-ledger";
  return "bg-flag";
}
