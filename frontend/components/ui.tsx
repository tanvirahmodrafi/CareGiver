"use client";
import Link from "next/link";
import type { DocStatus } from "@/lib/api";

const STATUS: Record<DocStatus, string> = {
  queued: "bg-slate-100 text-slate-700 ring-slate-200",
  processing: "bg-sky-50 text-sky-700 ring-sky-200",
  extracted: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  needs_review: "bg-amber-50 text-amber-800 ring-amber-200",
  approved: "bg-teal-50 text-teal-700 ring-teal-200",
  failed: "bg-rose-50 text-rose-700 ring-rose-200",
};

export function StatusBadge({ status }: { status: DocStatus }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${STATUS[status]}`}>
      {status === "processing" && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-sky-500" />}
      {status.replace("_", " ")}
    </span>
  );
}

export function Progress({ value, failed }: { value: number; failed?: boolean }) {
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
      <div className={`h-full rounded-full transition-all ${failed ? "bg-rose-400" : value >= 1 ? "bg-emerald-500" : "bg-sky-500"}`}
        style={{ width: `${Math.max(failed ? 100 : 3, Math.round(value * 100))}%` }} />
    </div>
  );
}

export function Card({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <div className={`rounded-xl border border-slate-200 bg-white shadow-sm ${className}`}>{children}</div>;
}

export function Button({ children, variant = "primary", ...p }: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "ghost" | "danger" }) {
  const v = {
    primary: "bg-slate-900 text-white hover:bg-slate-700 disabled:bg-slate-300",
    ghost: "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-50",
    danger: "border border-rose-300 bg-white text-rose-700 hover:bg-rose-50",
  }[variant];
  return <button {...p} className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition ${v} ${p.className ?? ""}`}>{children}</button>;
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</div>;
}

export function DocLink({ id, name }: { id: string; name: string }) {
  return <Link href={`/documents/${id}`} className="font-medium text-slate-900 hover:text-sky-700 hover:underline">{name}</Link>;
}

export function confColor(c: number | undefined) {
  if (c == null) return "";
  if (c >= 0.85) return "border-emerald-300";
  if (c >= 0.6) return "border-amber-300";
  return "border-rose-400 bg-rose-50/50";
}
