"use client";

import { useCallback, useEffect, useState } from "react";

import { EmptyState, ErrorState, SkeletonTable, TruncatedText } from "@/components/feedback/states";
import { SettingsShell } from "@/components/layout/settings-shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { RefreshIcon, SearchIcon, ShieldIcon } from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { DataTable, TablePagination, type TableColumn } from "@/components/ui/table";
import { useAuth } from "@/features/auth/auth-context";
import { ApiClientError, queryAuditEvents } from "@/services/api-client";
import type { AuditEventItem } from "@/types/api";

const PAGE_SIZE = 20;

const OUTCOME_OPTIONS = [
  { value: "", label: "All outcomes" },
  { value: "success", label: "Success" },
  { value: "denied", label: "Denied" },
  { value: "failure", label: "Failure" },
];

function summarizeMetadata(metadata: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(metadata)) {
    if (v === null || v === undefined || v === "") {
      continue;
    }
    const formatted = Array.isArray(v)
      ? v.join(", ")
      : typeof v === "object"
        ? JSON.stringify(v)
        : String(v);
    parts.push(`${k}: ${formatted}`);
    if (parts.length >= 3) {
      break;
    }
  }
  return parts.length > 0 ? parts.join(" · ") : "—";
}

/** Filterable, paginated organization security & admin audit log panel. */
export function AuditLogPanel() {
  const { activeOrganization, workspaceRevision } = useAuth();
  const [events, setEvents] = useState<AuditEventItem[]>([]);
  const [total, setTotal] = useState(0);
  const [availableActions, setAvailableActions] = useState<string[]>([]);
  const [availableEntities, setAvailableEntities] = useState<string[]>([]);

  const [searchQuery, setSearchQuery] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [actionFilter, setActionFilter] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState("");
  const [entityFilter, setEntityFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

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
      const res = await queryAuditEvents(activeOrganization.organization_id, {
        action: actionFilter || undefined,
        outcome: outcomeFilter || undefined,
        entity_type: entityFilter || undefined,
        date_from: dateFrom ? `${dateFrom}T00:00:00Z` : undefined,
        date_to: dateTo ? `${dateTo}T23:59:59Z` : undefined,
        q: appliedSearch || undefined,
        page,
        page_size: PAGE_SIZE,
      });
      setEvents(res.items);
      setTotal(res.total);
      setAvailableActions(res.available_actions);
      setAvailableEntities(res.available_entity_types);
    } catch (error) {
      setErrorMsg(error instanceof ApiClientError ? error.message : "Failed to load audit events.");
    } finally {
      setLoading(false);
    }
  }, [
    actionFilter,
    activeOrganization,
    appliedSearch,
    dateFrom,
    dateTo,
    entityFilter,
    outcomeFilter,
    page,
  ]);

  useEffect(() => {
    void loadEvents();
  }, [loadEvents, workspaceRevision]);

  const hasFilters = Boolean(
    appliedSearch || actionFilter || outcomeFilter || entityFilter || dateFrom || dateTo
  );

  function resetFilters() {
    setSearchQuery("");
    setAppliedSearch("");
    setActionFilter("");
    setOutcomeFilter("");
    setEntityFilter("");
    setDateFrom("");
    setDateTo("");
    setPage(1);
  }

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
      key: "actor",
      header: "Actor",
      widthClassName: "min-w-[11rem]",
      render: (ev) => (
        <div className="min-w-0 max-w-[14rem]">
          <p className="ts-truncate text-xs font-medium text-ink">
            {ev.actor_name ?? ev.actor_email ?? ev.actor_type}
          </p>
          {ev.actor_email && (
            <TruncatedText text={ev.actor_email} monospace className="text-[11px] text-muted" />
          )}
        </div>
      ),
    },
    {
      key: "action",
      header: "Action",
      widthClassName: "min-w-[10rem]",
      render: (ev) => (
        <TruncatedText text={ev.action} monospace className="max-w-[14rem] text-xs text-ink" />
      ),
    },
    {
      key: "target",
      header: "Target",
      render: (ev) => (
        <div className="min-w-0">
          <TruncatedText
            text={ev.entity_type}
            monospace
            className="max-w-[10rem] text-xs text-ink"
          />
          {ev.entity_id && (
            <span className="font-mono text-[11px] text-muted">
              {ev.entity_id.slice(0, 8)}
            </span>
          )}
        </div>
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
    {
      key: "details",
      header: "Details",
      widthClassName: "min-w-[12rem]",
      render: (ev) => (
        <TruncatedText
          text={summarizeMetadata(ev.metadata_json)}
          className="max-w-[20rem] text-xs text-muted"
        />
      ),
    },
  ];

  const actionOptions = [
    { value: "", label: "All actions" },
    ...availableActions.map((act) => ({ value: act, label: act })),
  ];
  const entityOptions = [
    { value: "", label: "All targets" },
    ...availableEntities.map((ent) => ({ value: ent, label: ent })),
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
          description="Filter events by actor, action, target type, outcome, or date window."
          actions={
            <Badge variant="neutral" monospace>
              {total} event{total === 1 ? "" : "s"}
            </Badge>
          }
        />
        <CardContent className="space-y-4">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              setAppliedSearch(searchQuery.trim());
              setPage(1);
            }}
            className="grid gap-3 rounded-lg border border-border-subtle bg-subtle/40 p-3 sm:grid-cols-2 lg:grid-cols-6"
          >
            <Input
              id="audit-search"
              label="Search"
              placeholder="Actor, action, entity, or ID..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              wrapperClassName="sm:col-span-2"
            />
            <Select
              id="audit-action-filter"
              label="Action"
              value={actionFilter}
              onChange={(e) => {
                setActionFilter(e.target.value);
                setPage(1);
              }}
              options={actionOptions}
            />
            <Select
              id="audit-outcome-filter"
              label="Outcome"
              value={outcomeFilter}
              onChange={(e) => {
                setOutcomeFilter(e.target.value);
                setPage(1);
              }}
              options={OUTCOME_OPTIONS}
            />
            <Select
              id="audit-entity-filter"
              label="Target type"
              value={entityFilter}
              onChange={(e) => {
                setEntityFilter(e.target.value);
                setPage(1);
              }}
              options={entityOptions}
            />
            <div className="flex items-end gap-2">
              <Button
                type="submit"
                variant="secondary"
                size="sm"
                leftIcon={<SearchIcon className="h-3.5 w-3.5" />}
              >
                Apply
              </Button>
              {hasFilters && (
                <Button type="button" variant="outline" size="sm" onClick={resetFilters}>
                  Reset
                </Button>
              )}
            </div>
            <Input
              id="audit-date-from"
              label="From date"
              type="date"
              value={dateFrom}
              onChange={(e) => {
                setDateFrom(e.target.value);
                setPage(1);
              }}
            />
            <Input
              id="audit-date-to"
              label="To date"
              type="date"
              value={dateTo}
              onChange={(e) => {
                setDateTo(e.target.value);
                setPage(1);
              }}
            />
          </form>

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
                rows={events}
                getRowKey={(ev) => ev.id}
                emptyState={
                  <EmptyState
                    icon={<ShieldIcon className="h-4 w-4" />}
                    title={hasFilters ? "No matching audit events" : "No audit events recorded yet"}
                    description={
                      hasFilters
                        ? "Adjust or reset your filters to inspect other workspace events."
                        : "Administrative actions, logins, membership changes, and production events will appear here."
                    }
                  />
                }
              />
              {total > PAGE_SIZE && (
                <TablePagination
                  page={page}
                  pageSize={PAGE_SIZE}
                  totalItems={total}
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
