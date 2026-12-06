"use client";

import Link from "next/link";
import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { cn } from "@/lib/cn";

export interface TabItem {
  id: string;
  label: string;
  badge?: ReactNode;
  content: ReactNode;
  disabled?: boolean;
}

export interface TabsProps {
  label: string;
  items: readonly TabItem[];
  defaultTabId?: string;
  activeTabId?: string;
  onTabChange?: (tabId: string) => void;
  className?: string;
}

/**
 * Accessible ARIA tablist/tabpanel component keeping tabs on a single horizontal row
 * with Arrow/Home/End keyboard navigation and border-based active underline.
 */
export function Tabs({
  label,
  items,
  defaultTabId,
  activeTabId,
  onTabChange,
  className,
}: TabsProps) {
  const baseId = useId();
  const listRef = useRef<HTMLDivElement>(null);
  const firstEnabled = items.find((item) => !item.disabled)?.id ?? items[0]?.id ?? "";
  const [uncontrolledId, setUncontrolledId] = useState(defaultTabId ?? firstEnabled);

  const selectedId = activeTabId ?? uncontrolledId;

  function selectTab(nextId: string) {
    if (activeTabId === undefined) {
      setUncontrolledId(nextId);
    }
    onTabChange?.(nextId);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>, currentIndex: number) {
    const enabledIndices = items
      .map((item, idx) => (!item.disabled ? idx : -1))
      .filter((idx) => idx >= 0);
    if (enabledIndices.length === 0) {
      return;
    }

    const pos = enabledIndices.indexOf(currentIndex);
    let nextIdx: number | undefined;
    if (event.key === "ArrowRight") {
      nextIdx = enabledIndices[(pos + 1) % enabledIndices.length];
    } else if (event.key === "ArrowLeft") {
      nextIdx = enabledIndices[(pos - 1 + enabledIndices.length) % enabledIndices.length];
    } else if (event.key === "Home") {
      nextIdx = enabledIndices[0];
    } else if (event.key === "End") {
      nextIdx = enabledIndices.at(-1);
    }

    if (nextIdx === undefined) {
      return;
    }

    event.preventDefault();
    const targetItem = items[nextIdx];
    if (!targetItem) {
      return;
    }
    selectTab(targetItem.id);
    const buttons = listRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
    const targetBtn = buttons?.[nextIdx];
    targetBtn?.focus();
    if (typeof targetBtn?.scrollIntoView === "function") {
      targetBtn.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }

  return (
    <div className={cn("space-y-4", className)}>
      <div
        ref={listRef}
        role="tablist"
        aria-label={label}
        className="flex flex-nowrap items-center gap-1 overflow-x-auto border-b border-border"
      >
        {items.map((item, idx) => {
          const isSelected = item.id === selectedId;
          const tabDomId = `${baseId}-tab-${item.id}`;
          return (
            <button
              key={item.id}
              id={tabDomId}
              type="button"
              role="tab"
              aria-selected={isSelected}
              tabIndex={isSelected ? 0 : -1}
              disabled={item.disabled}
              onClick={() => selectTab(item.id)}
              onKeyDown={(e) => handleKeyDown(e, idx)}
              className={cn(
                "inline-flex min-h-[44px] shrink-0 items-center gap-2 whitespace-nowrap px-3.5 py-2 text-sm font-medium transition-colors",
                isSelected ? "text-accent-text" : "text-muted hover:text-ink",
                item.disabled && "cursor-not-allowed opacity-50"
              )}
            >
              <span>{item.label}</span>
              {item.badge}
            </button>
          );
        })}
      </div>

      {items.map((item) => {
        const isSelected = item.id === selectedId;
        const tabDomId = `${baseId}-tab-${item.id}`;
        return (
          <div
            key={item.id}
            role="tabpanel"
            aria-labelledby={tabDomId}
            tabIndex={isSelected ? 0 : undefined}
            hidden={!isSelected}
          >
            {isSelected && item.content}
          </div>
        );
      })}
    </div>
  );
}

export interface SubNavTabItem {
  href: string;
  label: string;
  active: boolean;
}

/** Route-based section navigation styled consistently with Tabs without misusing role="tab". */
export function SubNavTabs({
  label,
  items,
  className,
}: {
  label: string;
  items: readonly SubNavTabItem[];
  className?: string;
}) {
  return (
    <nav
      aria-label={label}
      className={cn(
        "flex flex-nowrap items-center gap-1 overflow-x-auto border-b border-border",
        className
      )}
    >
      {items.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          aria-current={item.active ? "page" : undefined}
          className={cn(
            "ts-subnav-link relative inline-flex min-h-[44px] shrink-0 items-center whitespace-nowrap px-3.5 py-2 text-sm font-medium transition-colors",
            item.active ? "text-accent-text" : "text-muted hover:text-ink"
          )}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}
