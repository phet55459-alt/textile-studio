import {
  forwardRef,
  useId,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";

import { cn } from "@/lib/cn";

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  hideLabel?: boolean;
  hint?: ReactNode;
  error?: string | null;
  monospace?: boolean;
  wrapperClassName?: string;
}

/** Accessible labeled text input linking hints and validation errors via aria-describedby. */
export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  {
    id,
    label,
    hideLabel = false,
    hint,
    error,
    monospace = false,
    required,
    className,
    wrapperClassName,
    "aria-describedby": ariaDescribedBy,
    ...props
  },
  ref
) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const hintId = hint ? `${inputId}-hint` : undefined;
  const errorId = error ? `${inputId}-error` : undefined;
  const describedBy = [ariaDescribedBy, hintId, errorId].filter(Boolean).join(" ") || undefined;

  return (
    <div className={cn("flex flex-col gap-1", wrapperClassName)}>
      <div className={cn(hideLabel ? "visually-hidden" : "flex items-center gap-0.5")}>
        <label htmlFor={inputId} className="block text-sm font-medium text-ink">
          {label}
        </label>
        {required && !hideLabel && (
          <span aria-hidden="true" className="text-sm font-medium text-status-dangerText">
            *
          </span>
        )}
      </div>

      {hint && (
        <p id={hintId} className="text-xs text-muted">
          {hint}
        </p>
      )}

      <input
        ref={ref}
        id={inputId}
        required={required}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        className={cn(
          "block min-h-[44px] w-full rounded-md border bg-canvas/70 px-3 text-sm text-ink placeholder:text-muted/80",
          "disabled:cursor-not-allowed disabled:bg-subtle disabled:text-muted",
          error ? "border-status-dangerSolid" : "border-border focus:border-accent-text",
          monospace && "font-mono",
          className
        )}
        {...props}
      />

      {error && (
        <p id={errorId} role="alert" className="text-xs font-medium text-status-dangerText">
          {error}
        </p>
      )}
    </div>
  );
});

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  label: string;
  hideLabel?: boolean;
  hint?: ReactNode;
  error?: string | null;
  wrapperClassName?: string;
}

/** Accessible labeled multiline textarea preserving user resize capability. */
export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  {
    id,
    label,
    hideLabel = false,
    hint,
    error,
    required,
    rows = 3,
    className,
    wrapperClassName,
    "aria-describedby": ariaDescribedBy,
    ...props
  },
  ref
) {
  const autoId = useId();
  const fieldId = id ?? autoId;
  const hintId = hint ? `${fieldId}-hint` : undefined;
  const errorId = error ? `${fieldId}-error` : undefined;
  const describedBy = [ariaDescribedBy, hintId, errorId].filter(Boolean).join(" ") || undefined;

  return (
    <div className={cn("flex flex-col gap-1", wrapperClassName)}>
      <label
        htmlFor={fieldId}
        className={cn(hideLabel ? "visually-hidden" : "block text-sm font-medium text-ink")}
      >
        {label}
      </label>
      {hint && (
        <p id={hintId} className="text-xs text-muted">
          {hint}
        </p>
      )}
      <textarea
        ref={ref}
        id={fieldId}
        rows={rows}
        required={required}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        className={cn(
          "block w-full rounded-md border bg-canvas/70 px-3 py-2 text-sm text-ink placeholder:text-muted/80",
          "disabled:cursor-not-allowed disabled:bg-subtle disabled:text-muted",
          error ? "border-status-dangerSolid" : "border-border focus:border-accent-text",
          className
        )}
        {...props}
      />
      {error && (
        <p id={errorId} role="alert" className="text-xs font-medium text-status-dangerText">
          {error}
        </p>
      )}
    </div>
  );
});

export interface CheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  label: string;
  description?: string;
}

/** Accessible inline checkbox control with minimum 44px touch height. */
export const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(function Checkbox(
  { id, label, description, className, ...props },
  ref
) {
  const autoId = useId();
  const checkboxId = id ?? autoId;
  const descId = description ? `${checkboxId}-desc` : undefined;

  return (
    <div className="flex min-h-[44px] items-start gap-2.5 py-2">
      <input
        ref={ref}
        id={checkboxId}
        type="checkbox"
        aria-describedby={descId}
        style={{ accentColor: "var(--ts-accent)" }}
        className={cn("mt-0.5 h-4 w-4 shrink-0 rounded border-border", className)}
        {...props}
      />
      <div className="min-w-0">
        <label htmlFor={checkboxId} className="block cursor-pointer text-sm font-medium text-ink">
          {label}
        </label>
        {description && (
          <p id={descId} className="text-xs text-muted">
            {description}
          </p>
        )}
      </div>
    </div>
  );
});
