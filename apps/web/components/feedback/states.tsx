import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { AlertCircleIcon, RefreshIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";

/** Animated/static loading bar placeholder hidden from assistive tech inside status containers. */
export function Skeleton({ className }: { className?: string }) {
  return (
    <div aria-hidden="true" className={cn("animate-pulse rounded bg-slate-200/80", className)} />
  );
}

export function SkeletonCard({
  label = "Loading panel...",
  rows = 3,
}: {
  label?: string;
  rows?: number;
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-lg border border-border bg-surface p-5 shadow-panel"
    >
      <span className="visually-hidden">{label}</span>
      <Skeleton className="h-4 w-40" />
      <div className="mt-4 space-y-2.5">
        {Array.from({ length: rows }).map((_, idx) => (
          <Skeleton key={idx} className={cn("h-3.5", idx === rows - 1 ? "w-2/3" : "w-full")} />
        ))}
      </div>
    </div>
  );
}

export function SkeletonTable({
  label = "Loading table records...",
  rows = 4,
}: {
  label?: string;
  rows?: number;
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-md border border-border-subtle bg-surface p-4"
    >
      <span className="visually-hidden">{label}</span>
      <Skeleton className="h-7 w-full" />
      <div className="mt-3 space-y-2">
        {Array.from({ length: rows }).map((_, idx) => (
          <Skeleton key={idx} className="h-10 w-full" />
        ))}
      </div>
    </div>
  );
}

export interface EmptyStateProps {
  title: string;
  description: string;
  icon?: ReactNode;
  badge?: ReactNode;
  action?: ReactNode;
  className?: string;
}

/** Clear empty-state panel with concise guidance and optional action slot. */
export function EmptyState({
  title,
  description,
  icon,
  badge,
  action,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-start gap-3 rounded-lg border border-dashed border-border bg-subtle p-6 text-left",
        className
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        {icon && (
          <span className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-border bg-surface text-muted">
            {icon}
          </span>
        )}
        {badge}
      </div>
      <div>
        <h3 className="text-sm font-semibold text-ink">{title}</h3>
        <p className="mt-1 max-w-2xl text-sm text-muted">{description}</p>
      </div>
      {action && <div className="mt-1 flex flex-wrap gap-2">{action}</div>}
    </div>
  );
}

export interface ErrorStateProps {
  title?: string;
  message: string;
  code?: string | null;
  onRetry?: () => void;
  retryLabel?: string;
  actions?: ReactNode;
  compact?: boolean;
  className?: string;
}

/** Accessible alert state displaying safe error messaging and optional retry action. */
export function ErrorState({
  title,
  message,
  code,
  onRetry,
  retryLabel = "Retry",
  actions,
  compact = false,
  className,
}: ErrorStateProps) {
  return (
    <div
      role="alert"
      className={cn(
        "rounded-lg border border-status-dangerBorder bg-status-dangerBg text-status-dangerText",
        compact ? "p-3.5 text-sm" : "p-5",
        className
      )}
    >
      <div className="flex items-start gap-2.5">
        <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            {title && <p className="text-sm font-semibold text-status-dangerText">{title}</p>}
            {code && (
              <Badge variant="danger" monospace>
                {code}
              </Badge>
            )}
          </div>
          <p className={cn("text-sm text-status-dangerText", title && "mt-1")}>{message}</p>
          {(onRetry || actions) && (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {onRetry && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={onRetry}
                  leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
                >
                  {retryLabel}
                </Button>
              )}
              {actions}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/** Single-line ellipsis truncation keeping the full text string in the DOM for accessibility/search. */
export function TruncatedText({
  text,
  className,
  monospace = false,
}: {
  text: string;
  className?: string;
  monospace?: boolean;
}) {
  return (
    <span className={cn("ts-truncate block", monospace && "font-mono", className)}>{text}</span>
  );
}

/** Filename truncation keeping the file extension visible alongside the truncated stem. */
export function TruncatedFilename({
  filename,
  className,
}: {
  filename: string;
  className?: string;
}) {
  const dotIdx = filename.lastIndexOf(".");
  if (dotIdx <= 0 || dotIdx === filename.length - 1) {
    return <TruncatedText text={filename} monospace className={className} />;
  }
  const stem = filename.slice(0, dotIdx);
  const ext = filename.slice(dotIdx);
  return (
    <span className={cn("ts-filename font-mono", className)}>
      <span>{stem}</span>
      {ext}
    </span>
  );
}
