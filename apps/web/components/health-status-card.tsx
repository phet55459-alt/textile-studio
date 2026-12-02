"use client";

import { useCallback, useEffect, useState } from "react";

import { ErrorState, Skeleton } from "@/components/feedback/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { RefreshIcon } from "@/components/ui/icons";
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
    <Card aria-labelledby="backend-status-heading">
      <CardHeader
        title={<span id="backend-status-heading">Backend API Health</span>}
        description={
          <>
            Verifies connectivity to <code className="font-mono text-xs">/api/v1/health</code>.
          </>
        }
        actions={
          <Button
            variant="outline"
            size="sm"
            loading={state.status === "loading"}
            loadingText="Checking..."
            onClick={() => void loadHealth()}
            leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
          >
            Refresh status
          </Button>
        }
      />

      <CardContent aria-live="polite">
        {state.status === "loading" && (
          <div role="status" className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <span className="visually-hidden">Checking backend service availability...</span>
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        )}

        {state.status === "ready" && (
          <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-3">
            <div>
              <dt className="text-xs font-medium uppercase tracking-wide text-muted">Status</dt>
              <dd className="mt-1">
                <Badge variant="success" dot>
                  Online ({state.data.status})
                </Badge>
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
          <ErrorState
            compact
            title="Backend unreachable"
            code={state.code}
            message={state.message}
          />
        )}
      </CardContent>
    </Card>
  );
}
