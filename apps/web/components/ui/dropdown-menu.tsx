"use client";

import Link from "next/link";
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";

import { ChevronDownIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";

export interface DropdownMenuItem {
  id: string;
  label: string;
  href?: string;
  onSelect?: () => void;
  icon?: ReactNode;
  tone?: "default" | "danger";
  disabled?: boolean;
  separatorBefore?: boolean;
}

export interface DropdownMenuProps {
  triggerLabel: ReactNode;
  triggerAriaLabel?: string;
  items: readonly DropdownMenuItem[];
  header?: ReactNode;
  align?: "start" | "end";
  showChevron?: boolean;
  triggerClassName?: string;
}

/** Accessible command/link popup menu supporting arrow keys, Home/End, Escape, and focus return. */
export function DropdownMenu({
  triggerLabel,
  triggerAriaLabel,
  items,
  header,
  align = "end",
  showChevron = true,
  triggerClassName,
}: DropdownMenuProps) {
  const [open, setOpen] = useState(false);
  const [flipUp, setFlipUp] = useState(false);
  const [focusEdge, setFocusEdge] = useState<"first" | "last" | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerId = useId();
  const menuId = useId();

  const getEnabledItems = useCallback((): HTMLElement[] => {
    if (!menuRef.current) {
      return [];
    }
    return Array.from(
      menuRef.current.querySelectorAll<HTMLElement>('[role="menuitem"]:not([aria-disabled="true"])')
    ).filter((el) => !("disabled" in el && (el as HTMLButtonElement).disabled));
  }, []);

  const closeMenu = useCallback((restoreFocus: boolean) => {
    setOpen(false);
    setFocusEdge(null);
    if (restoreFocus) {
      requestAnimationFrame(() => {
        triggerRef.current?.focus();
      });
    }
  }, []);

  useEffect(() => {
    if (!open) {
      return;
    }
    const triggerRect = triggerRef.current?.getBoundingClientRect();
    const menuRect = menuRef.current?.getBoundingClientRect();
    if (triggerRect && menuRect && typeof window !== "undefined") {
      const spaceBelow = window.innerHeight - triggerRect.bottom;
      setFlipUp(spaceBelow < menuRect.height + 16 && triggerRect.top > spaceBelow);
    }

    if (focusEdge) {
      requestAnimationFrame(() => {
        const enabled = getEnabledItems();
        const target = focusEdge === "last" ? enabled.at(-1) : enabled[0];
        target?.focus();
      });
    }
  }, [focusEdge, getEnabledItems, open]);

  useEffect(() => {
    if (!open) {
      return;
    }

    const onPointerDown = (event: PointerEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        closeMenu(false);
      }
    };

    const onFocusIn = (event: FocusEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
        setFocusEdge(null);
      }
    };

    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("focusin", onFocusIn);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("focusin", onFocusIn);
    };
  }, [closeMenu, open]);

  function handleTriggerKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!open) {
        setFocusEdge("first");
        setOpen(true);
      } else {
        getEnabledItems()[0]?.focus();
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        setFocusEdge("last");
        setOpen(true);
      } else {
        getEnabledItems().at(-1)?.focus();
      }
    } else if (event.key === "Enter" || event.key === " ") {
      if (!open) {
        setFocusEdge("first");
      }
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      closeMenu(true);
    }
  }

  function handleMenuKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
      return;
    }

    if (event.key === "Tab") {
      setOpen(false);
      setFocusEdge(null);
      return;
    }

    const enabled = getEnabledItems();
    if (enabled.length === 0) {
      return;
    }

    const currentIndex = enabled.indexOf(document.activeElement as HTMLElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      const next = currentIndex < 0 ? 0 : (currentIndex + 1) % enabled.length;
      enabled[next]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      const prev =
        currentIndex < 0
          ? enabled.length - 1
          : (currentIndex - 1 + enabled.length) % enabled.length;
      enabled[prev]?.focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      enabled[0]?.focus();
    } else if (event.key === "End") {
      event.preventDefault();
      enabled.at(-1)?.focus();
    }
  }

  return (
    <div ref={containerRef} className="relative inline-block">
      <button
        ref={triggerRef}
        id={triggerId}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label={triggerAriaLabel}
        onClick={() => {
          setFocusEdge(null);
          setOpen((prev) => !prev);
        }}
        onKeyDown={handleTriggerKeyDown}
        className={cn(
          "inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border bg-surface px-3 py-1.5 text-sm font-medium text-ink transition-colors hover:bg-subtle",
          open && "bg-subtle",
          triggerClassName
        )}
      >
        {triggerLabel}
        {showChevron && (
          <ChevronDownIcon
            className={cn("h-4 w-4 text-muted transition-transform", open && "rotate-180")}
          />
        )}
      </button>

      {open && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-labelledby={triggerId}
          onKeyDown={handleMenuKeyDown}
          className={cn(
            "absolute z-40 min-w-[13.5rem] max-w-[calc(100vw-2rem)] rounded-lg border border-border bg-surface py-1 shadow-overlay",
            align === "end" ? "right-0" : "left-0",
            flipUp ? "bottom-full mb-1.5" : "top-full mt-1.5"
          )}
        >
          {header && (
            <div className="border-b border-border-subtle px-3 py-2 text-xs text-muted">
              {header}
            </div>
          )}

          {items.map((item) => {
            const itemClasses = cn(
              "flex min-h-[40px] w-full items-center gap-2 px-3 py-1.5 text-left text-sm transition-colors",
              "focus-visible:outline-offset-[-2px]",
              item.disabled
                ? "cursor-not-allowed text-slate-400"
                : item.tone === "danger"
                  ? "text-status-dangerText hover:bg-status-dangerBg"
                  : "text-ink hover:bg-subtle"
            );

            return (
              <div key={item.id}>
                {item.separatorBefore && <hr className="my-1 border-border-subtle" />}
                {item.href && !item.disabled ? (
                  <Link
                    href={item.href}
                    role="menuitem"
                    onClick={() => closeMenu(false)}
                    className={itemClasses}
                  >
                    {item.icon}
                    <span className="ts-truncate">{item.label}</span>
                  </Link>
                ) : (
                  <button
                    type="button"
                    role="menuitem"
                    aria-disabled={item.disabled || undefined}
                    disabled={item.disabled}
                    onClick={() => {
                      if (item.disabled) {
                        return;
                      }
                      closeMenu(true);
                      item.onSelect?.();
                    }}
                    className={itemClasses}
                  >
                    {item.icon}
                    <span className="ts-truncate">{item.label}</span>
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
