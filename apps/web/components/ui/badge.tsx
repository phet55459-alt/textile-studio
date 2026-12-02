import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "@/lib/cn";

export type BadgeVariant = "neutral" | "accent" | "success" | "warning" | "danger" | "info";

const BADGE_CLASSES: Record<BadgeVariant, string> = {
  neutral: "border-border-subtle bg-subtle text-ink-secondary",
  accent: "border-accent-border bg-accent-soft text-accent",
  success: "border-status-successBorder bg-status-successBg text-status-successText",
  warning: "border-status-warningBorder bg-status-warningBg text-status-warningText",
  danger: "border-status-dangerBorder bg-status-dangerBg text-status-dangerText",
  info: "border-status-infoBorder bg-status-infoBg text-status-infoText",
};

const DOT_CLASSES: Record<BadgeVariant, string> = {
  neutral: "bg-slate-500",
  accent: "bg-accent",
  success: "bg-emerald-600",
  warning: "bg-amber-600",
  danger: "bg-rose-600",
  info: "bg-blue-600",
};

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  variant?: BadgeVariant;
  dot?: boolean;
  icon?: ReactNode;
  monospace?: boolean;
}

/** Compact status pill pairing clear label text with optional semantic indicator. */
export function Badge({
  variant = "neutral",
  dot = false,
  icon,
  monospace = false,
  className,
  children,
  ...props
}: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-xs font-medium leading-5",
        monospace && "font-mono",
        BADGE_CLASSES[variant],
        className
      )}
      {...props}
    >
      {dot && (
        <span
          aria-hidden="true"
          className={cn("h-1.5 w-1.5 shrink-0 rounded-full", DOT_CLASSES[variant])}
        />
      )}
      {icon}
      <span>{children}</span>
    </span>
  );
}
