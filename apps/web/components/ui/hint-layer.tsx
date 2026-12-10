"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

/**
 * One delegated hint (tooltip) for the whole app.
 *
 * Any element with `data-tip="What this does"` shows that text on hover, after a short delay,
 * or at once on keyboard focus. Optional: `data-tip-title` adds a bold first line,
 * `data-tip-kbd="B"` a shortcut chip and `data-tip-side="top|bottom|left|right"` the
 * preferred side (default top). Use the `tip()` helper to spread these props. Hints are
 * portalled to <body>, so scrolling panels never clip them, and they flip and clamp to stay
 * on screen. Moving straight from one hint to the next shows it without the delay, like a
 * desktop toolbar. Esc, scrolling, typing or pressing anything hides the hint. While shown,
 * the target is described by it (`aria-describedby`) for screen readers.
 */

type Side = "top" | "bottom" | "left" | "right";

interface HintState {
  el: HTMLElement;
  text: string;
  title: string | null;
  kbd: string | null;
  side: Side;
}

const SHOW_DELAY_MS = 450;
const WARM_MS = 400;
const GAP = 8;
const MARGIN = 8;
export const HINT_ID = "ts-hint";

function hintTarget(node: EventTarget | null): HTMLElement | null {
  if (!(node instanceof Element)) {
    return null;
  }
  const el = node.closest<HTMLElement>("[data-tip]");
  return el && el.dataset.tip ? el : null;
}

export function HintLayer() {
  const [hint, setHint] = useState<HintState | null>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<number | null>(null);
  const currentRef = useRef<HTMLElement | null>(null);
  const lastHiddenRef = useRef(0);

  useEffect(() => {
    const clearTimer = () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
    const detach = (el: HTMLElement | null) => {
      if (!el) {
        return;
      }
      const ids = (el.getAttribute("aria-describedby") ?? "")
        .split(/\s+/)
        .filter((id) => id && id !== HINT_ID);
      if (ids.length) {
        el.setAttribute("aria-describedby", ids.join(" "));
      } else {
        el.removeAttribute("aria-describedby");
      }
    };
    const hide = () => {
      clearTimer();
      if (currentRef.current) {
        detach(currentRef.current);
        currentRef.current = null;
        lastHiddenRef.current = Date.now();
      }
      setHint(null);
      setPos(null);
    };
    const show = (el: HTMLElement) => {
      clearTimer();
      if (!el.isConnected || !el.dataset.tip) {
        return;
      }
      if (currentRef.current && currentRef.current !== el) {
        detach(currentRef.current);
      }
      currentRef.current = el;
      const ids = (el.getAttribute("aria-describedby") ?? "").split(/\s+/).filter(Boolean);
      if (!ids.includes(HINT_ID)) {
        el.setAttribute("aria-describedby", [...ids, HINT_ID].join(" "));
      }
      const side = (el.dataset.tipSide as Side | undefined) ?? "top";
      setHint({
        el,
        text: el.dataset.tip,
        title: el.dataset.tipTitle ?? null,
        kbd: el.dataset.tipKbd ?? null,
        side,
      });
    };
    const schedule = (el: HTMLElement) => {
      clearTimer();
      const warm = currentRef.current !== null || Date.now() - lastHiddenRef.current < WARM_MS;
      if (warm) {
        show(el);
      } else {
        timerRef.current = window.setTimeout(() => show(el), SHOW_DELAY_MS);
      }
    };

    const onPointerOver = (e: PointerEvent) => {
      if (e.pointerType === "touch") {
        return;
      }
      const el = hintTarget(e.target);
      if (el === currentRef.current && el !== null) {
        return;
      }
      if (!el) {
        if (currentRef.current || timerRef.current !== null) {
          hide();
        }
        return;
      }
      schedule(el);
    };
    const onPointerOut = (e: PointerEvent) => {
      const to = hintTarget(e.relatedTarget);
      if (!to) {
        hide();
      }
    };
    const onFocusIn = (e: FocusEvent) => {
      const el = hintTarget(e.target);
      if (el && el === e.target && el.matches(":focus-visible")) {
        show(el);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" || (currentRef.current && e.key.length === 1)) {
        hide();
      }
    };

    document.addEventListener("pointerover", onPointerOver, true);
    document.addEventListener("pointerout", onPointerOut, true);
    document.addEventListener("focusin", onFocusIn, true);
    document.addEventListener("focusout", hide, true);
    document.addEventListener("pointerdown", hide, true);
    document.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    return () => {
      clearTimer();
      document.removeEventListener("pointerover", onPointerOver, true);
      document.removeEventListener("pointerout", onPointerOut, true);
      document.removeEventListener("focusin", onFocusIn, true);
      document.removeEventListener("focusout", hide, true);
      document.removeEventListener("pointerdown", hide, true);
      document.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
    };
  }, []);

  // Hide if the target leaves the page (step change, dialog closing, list re-render).
  useEffect(() => {
    if (!hint) {
      return;
    }
    const id = window.setInterval(() => {
      if (!hint.el.isConnected) {
        setHint(null);
        setPos(null);
        currentRef.current = null;
      }
    }, 300);
    return () => window.clearInterval(id);
  }, [hint]);

  useLayoutEffect(() => {
    if (!hint || !boxRef.current) {
      return;
    }
    const r = hint.el.getBoundingClientRect();
    const b = boxRef.current.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const fits: Record<Side, boolean> = {
      top: r.top - GAP - b.height >= MARGIN,
      bottom: r.bottom + GAP + b.height <= vh - MARGIN,
      left: r.left - GAP - b.width >= MARGIN,
      right: r.right + GAP + b.width <= vw - MARGIN,
    };
    const opposite: Record<Side, Side> = {
      top: "bottom",
      bottom: "top",
      left: "right",
      right: "left",
    };
    const order: Side[] = [hint.side, opposite[hint.side], "top", "bottom", "right", "left"];
    const side = order.find((s) => fits[s]) ?? hint.side;
    let left: number;
    let top: number;
    if (side === "top" || side === "bottom") {
      left = r.left + r.width / 2 - b.width / 2;
      top = side === "top" ? r.top - GAP - b.height : r.bottom + GAP;
    } else {
      top = r.top + r.height / 2 - b.height / 2;
      left = side === "left" ? r.left - GAP - b.width : r.right + GAP;
    }
    left = Math.max(MARGIN, Math.min(left, vw - MARGIN - b.width));
    top = Math.max(MARGIN, Math.min(top, vh - MARGIN - b.height));
    setPos({ left: Math.round(left), top: Math.round(top) });
  }, [hint]);

  if (!hint || typeof document === "undefined") {
    return null;
  }
  return createPortal(
    <div
      ref={boxRef}
      id={HINT_ID}
      role="tooltip"
      className="ts-hint pointer-events-none fixed z-[100] max-w-[260px] rounded-lg bg-ink px-2.5 py-1.5 text-xs font-medium leading-snug text-white shadow-overlay"
      style={pos ? { left: pos.left, top: pos.top } : { left: -9999, top: -9999 }}
    >
      {hint.title || hint.kbd ? (
        <span className="mb-0.5 flex items-center justify-between gap-3 font-semibold">
          <span>{hint.title}</span>
          {hint.kbd ? (
            <kbd className="inline-flex min-w-[1.25rem] justify-center rounded border border-white/25 bg-white/10 px-1 font-sans text-[10px] font-semibold text-white/90">
              {hint.kbd}
            </kbd>
          ) : null}
        </span>
      ) : null}
      <span className={hint.title || hint.kbd ? "block font-normal text-white/85" : "block"}>
        {hint.text}
      </span>
    </div>,
    document.body
  );
}

export interface TipProps {
  "data-tip": string;
  "data-tip-title"?: string;
  "data-tip-kbd"?: string;
  "data-tip-side"?: Side;
}

/** Props that give an element a hint: `<button {...tip("Zooms in", { kbd: "+" })}>`. */
export function tip(
  text: string,
  opts: { title?: string; kbd?: string; side?: Side } = {}
): TipProps {
  return {
    "data-tip": text,
    ...(opts.title ? { "data-tip-title": opts.title } : {}),
    ...(opts.kbd ? { "data-tip-kbd": opts.kbd } : {}),
    ...(opts.side ? { "data-tip-side": opts.side } : {}),
  };
}
