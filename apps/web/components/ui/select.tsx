import { forwardRef, useId, type ReactNode, type SelectHTMLAttributes } from "react";

import { ChevronDownIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label: string;
  hideLabel?: boolean;
  hint?: ReactNode;
  error?: string | null;
  options?: readonly SelectOption[];
  wrapperClassName?: string;
}

/** Accessible native select control with progressive base-select styling and clear chevron. */
export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select(
  {
    id,
    label,
    hideLabel = false,
    hint,
    error,
    options,
    required,
    className,
    wrapperClassName,
    "aria-describedby": ariaDescribedBy,
    children,
    ...props
  },
  ref
) {
  const autoId = useId();
  const selectId = id ?? autoId;
  const hintId = hint ? `${selectId}-hint` : undefined;
  const errorId = error ? `${selectId}-error` : undefined;
  const describedBy = [ariaDescribedBy, hintId, errorId].filter(Boolean).join(" ") || undefined;

  return (
    <div className={cn("flex flex-col gap-1", wrapperClassName)}>
      <label
        htmlFor={selectId}
        className={cn(hideLabel ? "visually-hidden" : "block text-sm font-medium text-ink")}
      >
        {label}
      </label>

      {hint && (
        <p id={hintId} className="text-xs text-muted">
          {hint}
        </p>
      )}

      <div className="relative">
        <select
          ref={ref}
          id={selectId}
          required={required}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy}
          className={cn(
            "ts-select block min-h-[44px] w-full appearance-none rounded-md border bg-canvas/70 pl-3 pr-9 text-sm text-ink",
            "disabled:cursor-not-allowed disabled:bg-subtle disabled:text-muted",
            error ? "border-status-dangerSolid" : "border-border focus:border-accent-text",
            className
          )}
          {...props}
        >
          {options
            ? options.map((opt) => (
                <option key={opt.value} value={opt.value} disabled={opt.disabled}>
                  {opt.label}
                </option>
              ))
            : children}
        </select>

        <span className="pointer-events-none absolute inset-y-0 right-2.5 flex items-center text-muted">
          <ChevronDownIcon className="h-4 w-4" />
        </span>
      </div>

      {error && (
        <p id={errorId} role="alert" className="text-xs font-medium text-status-dangerText">
          {error}
        </p>
      )}
    </div>
  );
});
