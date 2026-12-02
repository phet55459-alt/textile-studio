"use client";

import { useId, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { ChevronLeftIcon, ChevronRightIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";

export interface TableColumn<T> {
  key: string;
  header: string;
  align?: "left" | "center" | "right";
  widthClassName?: string;
  cellClassName?: string;
  render: (row: T) => ReactNode;
}

export interface DataTableProps<T> {
  caption: string;
  hideCaption?: boolean;
  columns: readonly TableColumn<T>[];
  rows: readonly T[];
  getRowKey: (row: T) => string;
  emptyState?: ReactNode;
  dense?: boolean;
  stickyHeader?: boolean;
  maxHeightClassName?: string;
  className?: string;
}

const ALIGN_CLASSES: Record<NonNullable<TableColumn<unknown>["align"]>, string> = {
  left: "text-left",
  center: "text-center",
  right: "text-right",
};

/**
 * Accessible keyboard-scrollable data table with semantic caption, column scopes,
 * sticky headers, and dense prepress alignment.
 */
export function DataTable<T>({
  caption,
  hideCaption = true,
  columns,
  rows,
  getRowKey,
  emptyState,
  dense = false,
  stickyHeader = true,
  maxHeightClassName,
  className,
}: DataTableProps<T>) {
  const captionId = useId();

  if (rows.length === 0 && emptyState) {
    return <>{emptyState}</>;
  }

  return (
    <div
      tabIndex={0}
      role="region"
      aria-labelledby={captionId}
      className={cn(
        "ts-table-region rounded-md border border-border-subtle",
        maxHeightClassName,
        className
      )}
    >
      <table className="w-full border-separate border-spacing-0 text-left text-sm">
        <caption
          id={captionId}
          className={
            hideCaption
              ? "visually-hidden"
              : "border-b border-border-subtle bg-subtle px-4 py-2 text-left text-xs font-semibold text-ink"
          }
        >
          {caption}
        </caption>
        <thead className={cn(stickyHeader && "sticky top-0 z-10 bg-subtle")}>
          <tr>
            {columns.map((col) => (
              <th
                key={col.key}
                scope="col"
                className={cn(
                  "border-b border-border bg-subtle px-4 text-xs font-semibold uppercase tracking-wider text-muted",
                  dense ? "py-2" : "py-2.5",
                  ALIGN_CLASSES[col.align ?? "left"],
                  col.widthClassName
                )}
              >
                {col.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border-subtle bg-surface">
          {rows.map((row) => (
            <tr key={getRowKey(row)} className="hover:bg-subtle/70">
              {columns.map((col) => (
                <td
                  key={col.key}
                  className={cn(
                    "border-b border-border-subtle px-4 align-middle text-ink",
                    dense ? "py-2" : "py-3",
                    ALIGN_CLASSES[col.align ?? "left"],
                    col.cellClassName
                  )}
                >
                  {col.render(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export interface TablePaginationProps {
  page: number;
  pageSize: number;
  totalItems: number;
  onPageChange: (nextPage: number) => void;
  className?: string;
}

/** Compact table footer pagination control with tabular counts. */
export function TablePagination({
  page,
  pageSize,
  totalItems,
  onPageChange,
  className,
}: TablePaginationProps) {
  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const start = totalItems === 0 ? 0 : (safePage - 1) * pageSize + 1;
  const end = Math.min(totalItems, safePage * pageSize);

  return (
    <div
      className={cn(
        "flex flex-wrap items-center justify-between gap-3 px-1 pt-3 text-xs text-muted",
        className
      )}
    >
      <p className="tabular-nums">
        Showing <strong className="text-ink">{start}</strong>–
        <strong className="text-ink">{end}</strong> of{" "}
        <strong className="text-ink">{totalItems}</strong>
      </p>
      <div className="flex items-center gap-1.5">
        <Button
          variant="outline"
          size="sm"
          disabled={safePage <= 1}
          onClick={() => onPageChange(safePage - 1)}
          leftIcon={<ChevronLeftIcon className="h-3.5 w-3.5" />}
        >
          Previous
        </Button>
        <span className="px-2 font-mono tabular-nums text-ink">
          {safePage} / {totalPages}
        </span>
        <Button
          variant="outline"
          size="sm"
          disabled={safePage >= totalPages}
          onClick={() => onPageChange(safePage + 1)}
          rightIcon={<ChevronRightIcon className="h-3.5 w-3.5" />}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
