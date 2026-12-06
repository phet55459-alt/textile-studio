"use client";

import {
  cloneElement,
  isValidElement,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactElement,
  type ReactNode,
} from "react";

import { cn } from "@/lib/cn";

export interface TooltipProps {
  content: ReactNode;
  children: ReactElement<Record<string, unknown>>;
  side?: "top" | "bottom" | "right";
  className?: string;
}

/**
 * Accessible hover/focus tooltip compliant with WCAG 1.4.13 (dismissible via Esc,
 * hoverable over tooltip content, persistent until blur/leave) without focus stealing.
 */
export function Tooltip({ content, children, side = "top", className }: TooltipProps) {
  const [visible, setVisible] = useState(false);
  const tooltipId = useId();
  const wrapperRef = useRef<HTMLSpanElement>(null);
  const closeTimerRef = useRef<number | null>(null);

  const clearTimer = () => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  };

  const scheduleHide = () => {
    clearTimer();
    closeTimerRef.current = window.setTimeout(() => {
      setVisible(false);
    }, 90);
  };

  useEffect(() => {
    if (!visible) {
      return;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setVisible(false);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [visible]);

  useEffect(() => () => clearTimer(), []);

  const childWithAria = isValidElement(children)
    ? cloneElement(children, {
        "aria-describedby":
          [children.props["aria-describedby"] as string | undefined, tooltipId]
            .filter(Boolean)
            .join(" ") || tooltipId,
      })
    : children;

  const positionClasses: Record<NonNullable<TooltipProps["side"]>, string> = {
    top: "bottom-full left-1/2 -translate-x-1/2 mb-1.5",
    bottom: "top-full left-1/2 -translate-x-1/2 mt-1.5",
    right: "left-full top-1/2 -translate-y-1/2 ml-2",
  };

  return (
    <span
      ref={wrapperRef}
      className={cn("relative inline-flex items-center", className)}
      onMouseEnter={() => {
        clearTimer();
        setVisible(true);
      }}
      onMouseLeave={scheduleHide}
      onFocus={() => {
        clearTimer();
        setVisible(true);
      }}
      onBlur={(event) => {
        if (!wrapperRef.current?.contains(event.relatedTarget as Node | null)) {
          setVisible(false);
        }
      }}
    >
      {childWithAria}

      <span
        id={tooltipId}
        role="tooltip"
        aria-hidden={!visible}
        onMouseEnter={clearTimer}
        onMouseLeave={scheduleHide}
        className={cn(
          "pointer-events-auto absolute z-50 max-w-xs whitespace-normal rounded-md border border-border-strong bg-elevated px-2.5 py-1.5 text-xs font-normal leading-snug text-ink shadow-overlay",
          positionClasses[side],
          visible ? "block" : "sr-only"
        )}
      >
        {content}
      </span>
    </span>
  );
}
