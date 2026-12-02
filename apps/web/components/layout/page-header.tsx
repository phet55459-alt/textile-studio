import Link from "next/link";
import type { ReactNode } from "react";

import { ChevronRightIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";

export interface BreadcrumbItem {
  label: string;
  href?: string;
}

export interface PageHeaderProps {
  title: string;
  description?: ReactNode;
  breadcrumbs?: readonly BreadcrumbItem[];
  meta?: ReactNode;
  actions?: ReactNode;
  className?: string;
}

/**
 * Standardized compact page header with semantic breadcrumbs, title/description,
 * optional metadata badges, and right-aligned action slot.
 */
export function PageHeader({
  title,
  description,
  breadcrumbs,
  meta,
  actions,
  className,
}: PageHeaderProps) {
  return (
    <div className={cn("border-b border-border-subtle pb-4", className)}>
      {breadcrumbs && breadcrumbs.length > 0 && (
        <nav aria-label="Breadcrumb" className="mb-2">
          <ol className="flex flex-wrap items-center gap-1 text-xs text-muted">
            {breadcrumbs.map((crumb, idx) => {
              const isLast = idx === breadcrumbs.length - 1;
              return (
                <li key={`${crumb.label}-${idx}`} className="flex min-w-0 items-center gap-1">
                  {idx > 0 && <ChevronRightIcon className="h-3.5 w-3.5 shrink-0 text-slate-400" />}
                  {crumb.href && !isLast ? (
                    <Link
                      href={crumb.href}
                      className="ts-truncate max-w-[14rem] rounded px-1 py-0.5 hover:bg-subtle hover:text-ink"
                    >
                      {crumb.label}
                    </Link>
                  ) : (
                    <span
                      aria-current={isLast ? "page" : undefined}
                      className={cn(
                        "ts-truncate max-w-[18rem] px-1 py-0.5",
                        isLast ? "font-medium text-ink" : "text-muted"
                      )}
                    >
                      {crumb.label}
                    </span>
                  )}
                </li>
              );
            })}
          </ol>
        </nav>
      )}

      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="ts-truncate text-xl font-semibold tracking-tight text-ink sm:text-2xl">
              {title}
            </h1>
            {meta && <div className="flex flex-wrap items-center gap-1.5">{meta}</div>}
          </div>
          {description && <p className="mt-1 max-w-3xl text-sm text-muted">{description}</p>}
        </div>

        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </div>
  );
}
