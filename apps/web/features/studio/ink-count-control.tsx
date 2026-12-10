"use client";

import { useEffect, useId, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { tip } from "@/components/ui/hint-layer";
import { MinusIcon, PlusIcon, RefreshIcon, SparkleIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";

export interface InkCountControlProps {
  /** Inks in the current result, or null before the first detection. */
  count: number | null;
  /** Whether the current result came from the automatic count. */
  auto: boolean;
  min: number;
  max: number;
  busy: boolean;
  onDetect: (count: number | "auto") => void;
}

/**
 * How many screens to separate: Auto (the app finds every distinct ink) or an exact number
 * the user types. Typing never re-runs detection by itself; Enter or "Separate N" does.
 */
export function InkCountControl({ count, auto, min, max, busy, onDetect }: InkCountControlProps) {
  const inputId = useId();
  const [mode, setMode] = useState<"auto" | "exact">(auto || count === null ? "auto" : "exact");
  const [draft, setDraft] = useState(String(count ?? 8));

  // A new result (from either mode) resets the controls to describe it.
  useEffect(() => {
    setMode(auto || count === null ? "auto" : "exact");
    if (count !== null) {
      setDraft(String(count));
    }
  }, [auto, count]);

  const value = Number(draft);
  const valid = draft.trim() !== "" && Number.isInteger(value) && value >= min && value <= max;
  const unchanged = !auto && count !== null && valid && value === count;
  const showInvalid = mode === "exact" && !valid;

  function step(delta: number) {
    const base = Number.isFinite(value) && draft.trim() !== "" ? value : (count ?? 8);
    setDraft(String(Math.min(max, Math.max(min, Math.round(base) + delta))));
  }

  function submit(e?: FormEvent) {
    e?.preventDefault();
    if (valid && !busy && !unchanged) {
      onDetect(value);
    }
  }

  const status =
    count === null
      ? null
      : auto
        ? `Auto found ${count} ink${count === 1 ? "" : "s"}.`
        : `Separated into exactly ${count} ink${count === 1 ? "" : "s"}, as you set.`;

  return (
    <section
      aria-label="Number of screens"
      className="mb-4 space-y-2.5 rounded-xl border border-border-subtle bg-subtle/50 p-3"
    >
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs font-semibold text-ink-secondary">Number of screens</span>
        <div
          role="radiogroup"
          aria-label="How many screens"
          className="flex rounded-lg bg-surface p-0.5 ring-1 ring-border-subtle"
        >
          {(
            [
              {
                id: "auto",
                label: "Auto",
                hint: "Textile Studio finds every distinct ink, including thin outlines and small accents.",
              },
              {
                id: "exact",
                label: "Set number",
                hint: "Type exactly how many screens you want. The closest inks are combined or split to match.",
              },
            ] as const
          ).map((o) => (
            <button
              key={o.id}
              type="button"
              role="radio"
              aria-checked={mode === o.id}
              disabled={busy}
              onClick={() => {
                if (o.id === "auto") {
                  setMode("auto");
                  // Before the first detection the "Find all colours" button below runs it.
                  if (count !== null && !auto) {
                    onDetect("auto");
                  }
                } else {
                  setMode("exact");
                }
              }}
              {...tip(o.hint, {
                title: o.id === "auto" ? "Automatic ink count" : "Exact ink count",
              })}
              className={cn(
                "inline-flex h-7 items-center gap-1 rounded-md px-2.5 text-xs font-medium transition-colors disabled:opacity-50",
                mode === o.id
                  ? "bg-accent-soft text-accent-text"
                  : "text-ink-secondary hover:text-ink"
              )}
            >
              {o.id === "auto" && <RefreshIcon className="h-3 w-3" />}
              {o.label}
            </button>
          ))}
        </div>
      </div>

      {mode === "auto" && count === null && (
        <Button
          variant="primary"
          fullWidth
          disabled={busy}
          leftIcon={<SparkleIcon className="h-4 w-4" />}
          onClick={() => onDetect("auto")}
          {...tip("Detect every distinct ink in the artwork, including thin outlines.")}
        >
          Find all colours
        </Button>
      )}

      {mode === "exact" && (
        <form onSubmit={submit} className="flex items-center gap-1.5">
          <button
            type="button"
            aria-label="One screen fewer"
            disabled={busy || (valid && value <= min)}
            onClick={() => step(-1)}
            {...tip("One screen fewer.")}
            className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border bg-surface text-ink-secondary hover:border-border-strong disabled:opacity-40"
          >
            <MinusIcon className="h-3.5 w-3.5" />
          </button>
          <label htmlFor={inputId} className="sr-only">
            Number of screens ({min} to {max})
          </label>
          <input
            id={inputId}
            type="number"
            inputMode="numeric"
            min={min}
            max={max}
            step={1}
            value={draft}
            disabled={busy}
            onChange={(e) => setDraft(e.target.value)}
            aria-invalid={!valid || undefined}
            className={cn(
              "h-9 w-16 rounded-lg border bg-surface px-2 text-center text-sm font-semibold tabular-nums text-ink",
              valid ? "border-border" : "border-status-dangerBorder"
            )}
          />
          <button
            type="button"
            aria-label="One screen more"
            disabled={busy || (valid && value >= max)}
            onClick={() => step(1)}
            {...tip("One screen more.")}
            className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border bg-surface text-ink-secondary hover:border-border-strong disabled:opacity-40"
          >
            <PlusIcon className="h-3.5 w-3.5" />
          </button>
          <button
            type="submit"
            disabled={busy || !valid || unchanged}
            {...tip(
              valid
                ? `Detect the inks again with exactly ${value} screens.`
                : `Enter a number from ${min} to ${max}.`
            )}
            className="ml-auto inline-flex h-9 items-center rounded-lg bg-accent-solid px-3 text-xs font-semibold text-white hover:bg-accent-hover disabled:opacity-50"
          >
            {valid ? `Separate ${value}` : "Separate"}
          </button>
        </form>
      )}

      <p
        className={cn("text-xs", showInvalid ? "text-status-dangerText" : "text-muted")}
        aria-live="polite"
      >
        {showInvalid
          ? `Enter a whole number from ${min} to ${max}.`
          : mode === "exact" && !unchanged
            ? `Press Enter or Separate ${value} to detect exactly ${value} inks.`
            : (status ??
              "Auto finds every distinct ink. Choose Set number to fix how many screens you get.")}
      </p>
    </section>
  );
}
