"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  AlertCircleIcon,
  AlertTriangleIcon,
  CheckCircleIcon,
  CloseIcon,
  InfoIcon,
} from "@/components/ui/icons";
import { cn } from "@/lib/cn";

export type ToastVariant = "info" | "success" | "warning" | "error";

export interface ToastInput {
  title?: string;
  message: string;
  variant?: ToastVariant;
  durationMs?: number;
}

interface ToastRecord extends Required<Pick<ToastInput, "message" | "variant">> {
  id: string;
  title?: string;
  durationMs: number;
}

interface ToastContextValue {
  pushToast: (toast: ToastInput) => string;
  dismissToast: (id: string) => void;
  success: (message: string, title?: string) => string;
  error: (message: string, title?: string) => string;
  info: (message: string, title?: string) => string;
  warning: (message: string, title?: string) => string;
}

const ToastContext = createContext<ToastContextValue | null>(null);

const VARIANT_STYLES: Record<ToastVariant, string> = {
  info: "border-status-infoBorder bg-surface text-ink",
  success: "border-status-successBorder bg-surface text-ink",
  warning: "border-status-warningBorder bg-surface text-ink",
  error: "border-status-dangerBorder bg-surface text-ink",
};

const ICON_MAP: Record<ToastVariant, ReactNode> = {
  info: <InfoIcon className="mt-0.5 h-4 w-4 shrink-0 text-status-infoText" />,
  success: <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-status-successText" />,
  warning: <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-status-warningText" />,
  error: <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-status-dangerText" />,
};

/**
 * Accessible non-blocking toast stack pausing auto-dismiss on hover/focus,
 * announcing messages politely via centralized live region, and returning focus cleanly.
 */
export function ToastProvider({ children }: Readonly<{ children: ReactNode }>) {
  const [toasts, setToasts] = useState<ToastRecord[]>([]);
  const [liveAnnouncement, setLiveAnnouncement] = useState("");
  const pausedIdsRef = useRef<Set<string>>(new Set());
  const timersRef = useRef<Map<string, number>>(new Map());
  const priorFocusRef = useRef<HTMLElement | null>(null);
  const stackRef = useRef<HTMLDivElement>(null);
  const counterRef = useRef(0);

  const clearTimer = useCallback((id: string) => {
    const existing = timersRef.current.get(id);
    if (existing !== undefined) {
      window.clearTimeout(existing);
      timersRef.current.delete(id);
    }
  }, []);

  const dismissToast = useCallback(
    (id: string) => {
      clearTimer(id);
      pausedIdsRef.current.delete(id);
      const activeEl = typeof document !== "undefined" ? document.activeElement : null;
      const focusedInsideToast = Boolean(activeEl && stackRef.current?.contains(activeEl));

      setToasts((prev) => {
        const next = prev.filter((item) => item.id !== id);
        if (focusedInsideToast) {
          requestAnimationFrame(() => {
            const nextDismissBtn = stackRef.current?.querySelector<HTMLButtonElement>(
              'button[data-toast-dismiss="true"]'
            );
            if (nextDismissBtn) {
              nextDismissBtn.focus();
            } else {
              priorFocusRef.current?.focus();
              priorFocusRef.current = null;
            }
          });
        }
        return next;
      });
    },
    [clearTimer]
  );

  const scheduleDismiss = useCallback(
    (toast: ToastRecord) => {
      if (toast.durationMs <= 0 || pausedIdsRef.current.has(toast.id)) {
        return;
      }
      clearTimer(toast.id);
      const timerId = window.setTimeout(() => {
        dismissToast(toast.id);
      }, toast.durationMs);
      timersRef.current.set(toast.id, timerId);
    },
    [clearTimer, dismissToast]
  );

  const pushToast = useCallback(
    (input: ToastInput): string => {
      counterRef.current += 1;
      const id = `toast-${counterRef.current}`;
      const record: ToastRecord = {
        id,
        title: input.title,
        message: input.message,
        variant: input.variant ?? "info",
        durationMs: input.durationMs ?? (input.variant === "error" ? 0 : 4500),
      };

      if (
        typeof document !== "undefined" &&
        document.activeElement instanceof HTMLElement &&
        !stackRef.current?.contains(document.activeElement)
      ) {
        priorFocusRef.current = document.activeElement;
      }

      setToasts((prev) => {
        const alreadyVisible = prev.some(
          (item) => item.variant === record.variant && item.message === record.message
        );
        if (alreadyVisible && record.variant === "error") {
          return prev;
        }
        return [...prev.slice(-3), record];
      });
      setLiveAnnouncement(record.title ? `${record.title}: ${record.message}` : record.message);
      scheduleDismiss(record);
      return id;
    },
    [scheduleDismiss]
  );

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      for (const timerId of timers.values()) {
        window.clearTimeout(timerId);
      }
      timers.clear();
    };
  }, []);

  const value = useMemo<ToastContextValue>(
    () => ({
      pushToast,
      dismissToast,
      success: (message, title) => pushToast({ message, title, variant: "success" }),
      error: (message, title) => pushToast({ message, title, variant: "error" }),
      info: (message, title) => pushToast({ message, title, variant: "info" }),
      warning: (message, title) => pushToast({ message, title, variant: "warning" }),
    }),
    [dismissToast, pushToast]
  );

  return (
    <ToastContext.Provider value={value}>
      {children}

      <p className="visually-hidden">Screen reader announcements</p>
      <div aria-live="polite" aria-atomic="true" className="visually-hidden">
        {liveAnnouncement}
      </div>

      {toasts.length > 0 && (
        <div
          ref={stackRef}
          role="region"
          aria-label="Notifications"
          className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2"
        >
          {toasts.map((toast) => (
            <div
              key={toast.id}
              onMouseEnter={() => {
                pausedIdsRef.current.add(toast.id);
                clearTimer(toast.id);
              }}
              onMouseLeave={() => {
                pausedIdsRef.current.delete(toast.id);
                scheduleDismiss(toast);
              }}
              onFocus={() => {
                pausedIdsRef.current.add(toast.id);
                clearTimer(toast.id);
              }}
              onBlur={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                  pausedIdsRef.current.delete(toast.id);
                  scheduleDismiss(toast);
                }
              }}
              className={cn(
                "pointer-events-auto flex items-start gap-3 rounded-lg border p-3.5 shadow-overlay",
                VARIANT_STYLES[toast.variant]
              )}
            >
              {ICON_MAP[toast.variant]}
              <div className="min-w-0 flex-1 text-sm">
                {toast.title && <p className="font-semibold text-ink">{toast.title}</p>}
                <p className="break-words text-ink-secondary">{toast.message}</p>
              </div>
              <button
                type="button"
                data-toast-dismiss="true"
                aria-label="Dismiss notification"
                onClick={() => dismissToast(toast.id)}
                className="inline-flex min-h-[32px] min-w-[32px] shrink-0 items-center justify-center rounded text-muted hover:bg-subtle hover:text-ink"
              >
                <CloseIcon className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}
    </ToastContext.Provider>
  );
}

const NOOP_TOAST: ToastContextValue = {
  pushToast: () => "",
  dismissToast: () => undefined,
  success: () => "",
  error: () => "",
  info: () => "",
  warning: () => "",
};

/** Safe hook returning ToastProvider helpers (falls back gracefully in isolated unit tests). */
export function useToast(): ToastContextValue {
  return useContext(ToastContext) ?? NOOP_TOAST;
}
