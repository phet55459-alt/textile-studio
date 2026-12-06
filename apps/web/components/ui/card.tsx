import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "@/lib/cn";

export interface CardProps extends HTMLAttributes<HTMLElement> {
  as?: "section" | "article" | "div";
}

/** Restrained prepress panel container avoiding decorative gradients or heavy shadows. */
export function Card({ as = "section", className, children, ...props }: CardProps) {
  const Tag = as;
  return (
    <Tag
      className={cn("rounded-lg border border-border bg-surface shadow-panel", className)}
      {...props}
    >
      {children}
    </Tag>
  );
}

export interface CardHeaderProps {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  eyebrow?: ReactNode;
  headingLevel?: "h1" | "h2" | "h3";
  className?: string;
}

/** Standardized compact card header with title, optional metadata/description, and actions. */
export function CardHeader({
  title,
  description,
  actions,
  eyebrow,
  headingLevel = "h2",
  className,
}: CardHeaderProps) {
  const Heading = headingLevel;
  const headingClass =
    headingLevel === "h1"
      ? "text-lg font-semibold text-ink sm:text-xl"
      : "text-sm font-semibold text-ink sm:text-base";
  return (
    <div
      className={cn(
        "flex flex-wrap items-start justify-between gap-3 border-b border-border-subtle px-4 py-3.5 sm:px-5",
        className
      )}
    >
      <div className="min-w-0 flex-1">
        {eyebrow && (
          <p className="text-[11px] font-semibold uppercase tracking-wider text-accent-text">
            {eyebrow}
          </p>
        )}
        <Heading className={headingClass}>{title}</Heading>
        {description && <p className="mt-0.5 text-xs text-muted sm:text-sm">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export interface CardContentProps extends HTMLAttributes<HTMLDivElement> {
  flush?: boolean;
  compact?: boolean;
}

export function CardContent({
  flush = false,
  compact = false,
  className,
  children,
  ...props
}: CardContentProps) {
  return (
    <div className={cn(!flush && (compact ? "p-4" : "p-4 sm:p-5"), className)} {...props}>
      {children}
    </div>
  );
}

export function CardFooter({ className, children, ...props }: HTMLAttributes<HTMLElement>) {
  return (
    <footer
      className={cn(
        "flex flex-wrap items-center justify-between gap-3 border-t border-border-subtle bg-subtle px-4 py-3 sm:px-5",
        className
      )}
      {...props}
    >
      {children}
    </footer>
  );
}
