"use client";

/** Shared console widgets: section headers, KPI cards, status badges, empty states. */

import type { ReactNode } from "react";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

export function SectionHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <h2 className="text-lg font-semibold tracking-tight sm:text-xl">{title}</h2>
        {description ? <p className="mt-1 text-sm text-muted-foreground">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function KpiCard({
  label,
  value,
  hint,
  icon,
  tone = "default",
  loading,
}: {
  label: string;
  value: string;
  hint?: string;
  icon?: ReactNode;
  tone?: "default" | "good" | "warn" | "bad";
  loading?: boolean;
}) {
  const toneClass = {
    default: "text-foreground",
    good: "text-emerald-600 dark:text-emerald-400",
    warn: "text-amber-600 dark:text-amber-400",
    bad: "text-red-600 dark:text-red-400",
  }[tone];
  return (
    <Card className="min-w-0">
      <CardContent className="p-3 sm:p-4">
        <div className="flex items-start justify-between gap-2">
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground sm:text-xs">{label}</p>
          {icon ? <span className="shrink-0 text-muted-foreground">{icon}</span> : null}
        </div>
        {loading ? (
          <Skeleton className="mt-2 h-7 w-20" />
        ) : (
          <p className={cn("mt-1 truncate text-xl font-semibold tabular-nums sm:text-2xl", toneClass)} title={value}>{value}</p>
        )}
        {hint ? <p className="mt-1 truncate text-xs text-muted-foreground" title={hint}>{hint}</p> : null}
      </CardContent>
    </Card>
  );
}

export function StatusBadge({ state }: { state: string }) {
  const map: Record<string, { label: string; className: string }> = {
    healthy: { label: "healthy", className: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30" },
    closed: { label: "closed", className: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30" },
    recovering: { label: "recovering", className: "bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30" },
    half_open: { label: "half-open", className: "bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30" },
    degraded: { label: "degraded", className: "bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30" },
    unhealthy: { label: "unhealthy", className: "bg-red-500/15 text-red-700 dark:text-red-400 border-red-500/30" },
    open: { label: "open", className: "bg-red-500/15 text-red-700 dark:text-red-400 border-red-500/30" },
    unreachable: { label: "unreachable", className: "bg-red-500/15 text-red-700 dark:text-red-400 border-red-500/30" },
  };
  const entry = map[state] ?? { label: state, className: "bg-muted text-muted-foreground border-border" };
  return <Badge variant="outline" className={entry.className}>{entry.label}</Badge>;
}

export function HttpBadge({ status }: { status: number }) {
  const cls =
    status < 300
      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30"
      : status < 500
        ? "bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30"
        : "bg-red-500/15 text-red-700 dark:text-red-400 border-red-500/30";
  return <Badge variant="outline" className={cn("font-mono", cls)}>{status}</Badge>;
}

export function EmptyState({ icon, title, description }: { icon?: ReactNode; title: string; description?: string }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed px-4 py-10 text-center sm:px-6">
      {icon ? <div className="mb-2 text-muted-foreground">{icon}</div> : null}
      <p className="text-sm font-medium">{title}</p>
      {description ? <p className="mt-1 max-w-sm text-xs text-muted-foreground">{description}</p> : null}
    </div>
  );
}

export function LiveDot({ className }: { className?: string }) {
  return (
    <span className={cn("relative flex h-2 w-2", className)}>
      <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-60" />
      <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
    </span>
  );
}
