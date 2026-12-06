"use client";

import Link from "next/link";
import { CheckCircleIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";

export interface WorkflowStepItem {
  id: string;
  label: string;
  detail?: string;
  status: "complete" | "active" | "upcoming";
  href?: string;
}

export interface WorkflowStepperProps {
  steps: readonly WorkflowStepItem[];
  label?: string;
  className?: string;
}

/**
 * React Bits Stepper-inspired production pipeline indicator mapping real backend job stages
 * (`Upload Artwork` -> `Palette` -> `Separations` -> `Preflight` -> `Export`) cleanly.
 */
export function WorkflowStepper({
  steps,
  label = "Prepress pipeline stages",
  className,
}: WorkflowStepperProps) {
  return (
    <nav
      aria-label={label}
      className={cn(
        "rounded-lg border border-border bg-surface px-4 py-3 shadow-panel",
        className
      )}
    >
      <ol className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5">
        {steps.map((step, idx) => {
          const isComplete = step.status === "complete";
          const isActive = step.status === "active";

          const inner = (
            <div
              className={cn(
                "flex min-h-[44px] items-center gap-2.5 rounded-md border px-3 py-2 transition-colors",
                isActive
                  ? "border-accent-border bg-accent-soft text-ink"
                  : isComplete
                    ? "border-status-successBorder/60 bg-status-successBg/60 text-ink"
                    : "border-border-subtle bg-subtle/40 text-muted"
              )}
            >
              <span
                className={cn(
                  "grid h-6 w-6 shrink-0 place-items-center rounded-full text-xs font-semibold tabular-nums",
                  isActive
                    ? "bg-accent-solid text-white"
                    : isComplete
                      ? "bg-emerald-500/20 text-status-successText"
                      : "border border-border bg-canvas text-muted"
                )}
                aria-hidden="true"
              >
                {isComplete ? <CheckCircleIcon className="h-3.5 w-3.5" /> : idx + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span
                  className={cn(
                    "block truncate text-xs font-semibold",
                    isActive ? "text-ink" : isComplete ? "text-status-successText" : "text-ink-secondary"
                  )}
                >
                  {step.label}
                </span>
                {step.detail && (
                  <span className="block truncate text-[11px] text-muted">{step.detail}</span>
                )}
              </span>
            </div>
          );

          return (
            <li key={step.id} aria-current={isActive ? "step" : undefined}>
              {step.href ? (
                <Link href={step.href} className="block rounded-md focus-visible:outline-offset-2">
                  {inner}
                </Link>
              ) : (
                inner
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

export default WorkflowStepper;
