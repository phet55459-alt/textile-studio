"use client";

import { useCallback, useEffect, useState } from "react";

import { EmptyState, ErrorState, SkeletonTable, TruncatedText } from "@/components/feedback/states";
import { SettingsShell } from "@/components/layout/settings-shell";
import { ProtectedGate } from "@/components/protected-gate";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { RefreshIcon, ShieldIcon } from "@/components/ui/icons";
import { DataTable, TablePagination, type TableColumn } from "@/components/ui/table";
import { useAuth } from "@/features/auth/auth-context";
import { ApiClientError, listAuditEvents } from "@/services/api-client";
import type { AuditEventItem } from "@/types/api";

const PAGE_SIZE = 20;

function AuditSettingsContent() {
  const { activeOrganization, workspaceRevision } = useAuth();
  const [events, setEvents] = useState<AuditEventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [page, setPage] = useState(1);

  const loadEvents = useCallback(async () => {
    if (!activeOrganization) {
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const rows = await listAuditEvents(activeOrganization.organization_id);
      setEvents(rows);
      setPage(1);
    } catch (error) {
      setErrorMsg(error instanceof ApiClientError ? error.message : "Failed to load audit events.");
    } finally {
      setLoading(false);
    }
  }, [activeOrganization]);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents, workspaceRevision]);

  const pagedEvents = events.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  const columns: TableColumn<AuditEventItem>[] = [
    {
      key: "timestamp",
      header: "Timestamp",
      widthClassName: "whitespace-nowrap",
      render: (ev) => (
        <span className="font-mono text-xs tabular-nums text-muted">
          {new Date(ev.created_at).toLocaleString()}
        </span>
      ),
    },
    {
      key: "action",
      header: "Action",
      widthClassName: "min-w-[12rem]",
      render: (ev) => (
        <TruncatedText text={ev.action} monospace className="max-w-[18rem] text-xs text-ink" />
      ),
    },
    {
      key: "target",
      header: "Target",
      render: (ev) => (
        <TruncatedText
          text={ev.entity_type}
          monospace
          className="max-w-[12rem] text-xs text-muted"
        />
      ),
    },
    {
      key: "outcome",
      header: "Outcome",
      render: (ev) => (
        <Badge
          variant={
            ev.outcome === "success"
              ? "success"
              : ev.outcome === "denied" || ev.outcome === "failure"
                ? "danger"
                : "neutral"
          }
          dot
        >
          {ev.outcome}
        </Badge>
      ),
    },
  ];

  return (
    <SettingsShell
      title="Audit Log"
      description={`Immutable security and administrative event history for ${activeOrganization?.organization_name ?? "this workspace"}.`}
      actions={
        <Button
          variant="outline"
          size="sm"
          loading={loading}
          onClick={() => void loadEvents()}
          leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
        >
          Refresh log
        </Button>
      }
    >
      <Card>
        <CardHeader
          title="Security & Administrative Events"
          actions={
            <Badge variant="neutral" monospace>
              {events.length} events
            </Badge>
          }
        />
        <CardContent>
          {loading && <SkeletonTable label="Loading audit events..." rows={5} />}

          {!loading && errorMsg && (
            <ErrorState
              title="Could not load audit log"
              message={errorMsg}
              onRetry={() => void loadEvents()}
            />
          )}

          {!loading && !errorMsg && (
            <>
              <DataTable
                caption="Organization Audit Log"
                dense
                columns={columns}
                rows={pagedEvents}
                getRowKey={(ev) => ev.id}
                emptyState={
                  <EmptyState
                    icon={<ShieldIcon className="h-4 w-4" />}
                    title="No audit events recorded yet"
                    description="Administrative actions, logins, membership changes, and role updates will appear here."
                  />
                }
              />
              {events.length > PAGE_SIZE && (
                <TablePagination
                  page={page}
                  pageSize={PAGE_SIZE}
                  totalItems={events.length}
                  onPageChange={setPage}
                />
              )}
            </>
          )}
        </CardContent>
      </Card>
    </SettingsShell>
  );
}

export default function AuditSettingsPage() {
  return (
    <ProtectedGate requiredPermission="audit:view">
      <AuditSettingsContent />
    </ProtectedGate>
  );
}
