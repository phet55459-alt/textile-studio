"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiClientError, getBackendHealth } from "@/services/api-client";
import type { HealthResponse } from "@/types/api";

type HealthState =
  | { status: "loading" }
  | { status: "ready"; data: HealthResponse }
  | { status: "error"; message: string; code: string };

/** Displays live backend API liveness state with retry handling. */
export function HealthStatusCard() {
  const [state, setState] = useState<HealthState>({ status: "loading" });

  const loadHealth = useCallback(async (signal?: AbortSignal) => {
    setState({ status: "loading" });
    try {
      const data = await getBackendHealth(signal);
      setState({ status: "ready", data });
    } catch (error) {
      if (signal?.aborted) {
        return;
      }
      if (error instanceof ApiClientError) {
        setState({ status: "error", message: error.message, code: error.code });
        return;
      }
      setState({
        status: "error",
        message: "Failed to check backend status.",
        code: "UNKNOWN_ERROR",
      });
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadHealth(controller.signal);
    return () => controller.abort();
  }, [loadHealth]);

  return (
    <section
      aria-labelledby="backend-status-heading"
      className="rounded-lg border border-border bg-surface p-5 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="backend-status-heading" className="text-base font-semibold text-ink">
            Backend API Health
          </h2>
          <p className="mt-1 text-sm text-muted">
            Verifies connectivity to <code className="font-mono text-xs">/api/v1/health</code>.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadHealth()}
          disabled={state.status === "loading"}
          className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border bg-surface px-4 py-2 text-sm font-medium text-ink transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {state.status === "loading" ? "Checking..." : "Refresh status"}
        </button>
      </div>

      <div className="mt-4 border-t border-slate-200 pt-4" aria-live="polite">
        {state.status === "loading" && (
          <p className="text-sm text-muted">Checking backend service availability...</p>
        )}

        {state.status === "ready" && (
          <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-muted">Status</dt>
              <dd className="mt-1 inline-flex items-center gap-2 font-medium text-emerald-700">
                <span className="h-2 w-2 rounded-full bg-emerald-600" aria-hidden="true" />
                Online ({state.data.status})
              </dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-muted">Service</dt>
              <dd className="mt-1 font-mono text-xs text-ink">
                {state.data.service} v{state.data.version}
              </dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-muted">
                Environment
              </dt>
              <dd className="mt-1 font-mono text-xs text-ink">{state.data.environment}</dd>
            </div>
          </dl>
        )}

        {state.status === "error" && (
          <div
            role="alert"
            className="rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-900"
          >
            <p className="font-medium">Backend unreachable ({state.code})</p>
            <p className="mt-1 text-rose-800">{state.message}</p>
          </div>
        )}
      </div>
    </section>
  );
}
