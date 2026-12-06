"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { EmptyState, ErrorState, SkeletonCard } from "@/components/feedback/states";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  AlertTriangleIcon,
  CheckCircleIcon,
  ClockIcon,
  FileIcon,
  RefreshIcon,
  ShieldIcon,
} from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { ActivityTimeline } from "@/features/projects/activity-feed";
import { formatTimestamp } from "@/features/projects/formatters";
import { cn } from "@/lib/cn";
import {
  ApiClientError,
  getJobRevisions,
  getRevisionDetail,
  restoreJobRevision,
} from "@/services/api-client";
import type {
  JobDetail,
  JobRevisionsState,
  RevisionDetailResponse,
  RevisionHistoryItem,
  RevisionRestoreResponse,
} from "@/types/api";

export interface RevisionHistoryPanelProps {
  organizationId: string;
  job: JobDetail;
  canView: boolean;
  canRestore: boolean;
  syncVersion?: number;
  onRevisionRestored?: (result: RevisionRestoreResponse) => void;
}

const CHANGE_TYPE_LABELS: Record<string, string> = {
  job_created: "Job Init",
  artwork_uploaded: "Artwork",
  artwork_replaced: "Replace Art",
  artwork_removed: "Detach Art",
  palette_confirmed: "Palette",
  separation_generated: "Separation",
  edit_draft: "Edit Draft",
  plate_edits_saved: "Plate Edits",
  revision_restored: "Restored",
  revision_saved: "Saved",
  revision_updated: "Updated",
};

function preflightVariant(status: string | null): BadgeVariant {
  if (status === "error") {
    return "danger";
  }
  if (status === "warning") {
    return "warning";
  }
  if (status === "pass") {
    return "success";
  }
  return "neutral";
}

function formatChangeLabel(changeType: string): string {
  return CHANGE_TYPE_LABELS[changeType] ?? changeType.replaceAll("_", " ");
}

/** Ordered Phase 12 revision timeline, inspector, and non-destructive recovery workspace. */
export function RevisionHistoryPanel({
  organizationId,
  job,
  canView,
  canRestore,
  syncVersion = 0,
  onRevisionRestored,
}: RevisionHistoryPanelProps) {
  const toast = useToast();

  const [state, setState] = useState<JobRevisionsState | null>(null);
  const [loading, setLoading] = useState(canView);
  const [error, setError] = useState<string | null>(null);

  const [selectedRevisionId, setSelectedRevisionId] = useState<string | null>(null);
  const [detail, setDetail] = useState<RevisionDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [restoreTarget, setRestoreTarget] = useState<RevisionHistoryItem | null>(null);
  const [restoreNotes, setRestoreNotes] = useState("");
  const [restoring, setRestoring] = useState(false);

  const loadRevisions = useCallback(async () => {
    if (!canView) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const next = await getJobRevisions(organizationId, job.id);
      setState(next);
      setSelectedRevisionId((prev) => {
        if (prev && next.revisions.some((item) => item.id === prev)) {
          return prev;
        }
        return next.current_revision_id ?? next.revisions[0]?.id ?? null;
      });
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Unable to load job revision history."
      );
    } finally {
      setLoading(false);
    }
  }, [canView, job.id, organizationId]);

  useEffect(() => {
    void loadRevisions();
  }, [loadRevisions, syncVersion]);

  useEffect(() => {
    if (!canView || !selectedRevisionId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    setDetailError(null);
    void getRevisionDetail(organizationId, job.id, selectedRevisionId)
      .then((res) => {
        if (!cancelled) {
          setDetail(res);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setDetailError(
            err instanceof ApiClientError ? err.message : "Unable to load revision details."
          );
        }
      })
      .finally(() => {
        if (!cancelled) {
          setDetailLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [canView, job.id, organizationId, selectedRevisionId, syncVersion]);

  const revisionNumberById = useMemo(() => {
    const map = new Map<string, number>();
    for (const item of state?.revisions ?? []) {
      map.set(item.id, item.revision_number);
    }
    return map;
  }, [state]);

  const selectedSummary = useMemo(
    () => state?.revisions.find((item) => item.id === selectedRevisionId) ?? null,
    [selectedRevisionId, state]
  );

  async function handleConfirmRestore() {
    if (!restoreTarget) {
      return;
    }
    setRestoring(true);
    try {
      const res = await restoreJobRevision(organizationId, job.id, restoreTarget.id, {
        notes: restoreNotes.trim() || null,
      });
      setState(res.revisions_state);
      setSelectedRevisionId(res.restored_revision.id);
      setRestoreTarget(null);
      setRestoreNotes("");
      toast.success(
        `Restored Rev #${res.source_revision_number} as new active Rev #${res.restored_revision.revision_number}.`
      );
      onRevisionRestored?.(res);
    } catch (err) {
      toast.error(
        err instanceof ApiClientError ? err.message : "Unable to restore historical revision."
      );
    } finally {
      setRestoring(false);
    }
  }

  if (!canView) {
    return null;
  }

  if (loading && !state) {
    return <SkeletonCard rows={4} label="Loading revision history..." />;
  }

  if (error && !state) {
    return (
      <Card>
        <CardHeader title="Revision History & Recovery" />
        <CardContent>
          <ErrorState
            title="Could not load revision history"
            message={error}
            onRetry={() => void loadRevisions()}
          />
        </CardContent>
      </Card>
    );
  }

  const revisions = state?.revisions ?? [];

  return (
    <Card>
      <CardHeader
        title="Revision History & Recovery"
        description="Immutable version lineage across artwork, palette, separations, edits, preflight, and exports."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {state?.has_working_draft ? (
              <Badge variant="warning" icon={<AlertTriangleIcon className="h-3.5 w-3.5" />}>
                Working draft active
              </Badge>
            ) : null}
            <Badge variant="neutral">
              {revisions.length} revision{revisions.length === 1 ? "" : "s"}
            </Badge>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void loadRevisions()}
              loading={loading}
              leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
            >
              Refresh
            </Button>
          </div>
        }
      />
      <CardContent>
        {revisions.length === 0 ? (
          <EmptyState
            icon={<ClockIcon className="h-4 w-4" />}
            title="No revisions recorded yet"
            description="Uploading artwork, confirming palettes, or generating separations creates ordered revisions here."
          />
        ) : (
          <div className="grid gap-5 lg:grid-cols-12">
            <div className="space-y-2.5 lg:col-span-5">
              <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-muted">
                <span>Revision Timeline (Newest First)</span>
                {!canRestore ? <span>Read-only access</span> : null}
              </div>
              <ol className="space-y-2" aria-label="Job revision timeline">
                {revisions.map((item) => {
                  const isSelected = item.id === selectedRevisionId;
                  const actor =
                    item.created_by?.full_name ?? item.created_by?.email ?? "Workspace system";
                  const parentNum = item.parent_revision_id
                    ? revisionNumberById.get(item.parent_revision_id)
                    : undefined;

                  return (
                    <li key={item.id}>
                      <button
                        type="button"
                        onClick={() => setSelectedRevisionId(item.id)}
                        aria-current={isSelected ? "true" : undefined}
                        className={cn(
                          "w-full rounded-lg border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
                          isSelected
                            ? "border-accent bg-accent-soft/40 shadow-sm"
                            : "border-border-subtle bg-surface hover:border-border hover:bg-subtle/60"
                        )}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono text-sm font-semibold text-ink">
                              Rev #{item.revision_number}
                            </span>
                            <Badge variant="neutral">{formatChangeLabel(item.change_type)}</Badge>
                            {item.is_current ? (
                              <Badge
                                variant="accent"
                                icon={<CheckCircleIcon className="h-3 w-3" />}
                              >
                                Current
                              </Badge>
                            ) : null}
                            {item.is_latest && !item.is_current ? (
                              <Badge variant="success">Latest Saved</Badge>
                            ) : null}
                            {item.is_working_draft ? (
                              <Badge variant="warning">Working Draft</Badge>
                            ) : null}
                            {item.status === "approved" || item.is_locked ? (
                              <Badge variant="info" icon={<ShieldIcon className="h-3 w-3" />}>
                                Approved / Locked
                              </Badge>
                            ) : null}
                          </div>
                          <time
                            dateTime={item.created_at}
                            className="font-mono text-[11px] text-muted"
                          >
                            {formatTimestamp(item.created_at)}
                          </time>
                        </div>

                        <p className="mt-1.5 text-sm font-medium text-ink">{item.change_summary}</p>

                        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                          <span>By {actor}</span>
                          {parentNum ? <span>Parent: Rev #{parentNum}</span> : null}
                          {item.source_filename ? (
                            <span className="inline-flex items-center gap-1">
                              <FileIcon className="h-3 w-3" />
                              {item.source_filename}
                            </span>
                          ) : null}
                          {item.plate_count > 0 ? <span>{item.plate_count} plates</span> : null}
                          {item.latest_preflight_status ? (
                            <Badge variant={preflightVariant(item.latest_preflight_status)}>
                              PF: {item.latest_preflight_status.toUpperCase()}
                            </Badge>
                          ) : null}
                          {item.export_count > 0 ? (
                            <Badge variant="neutral">
                              {item.export_count} export{item.export_count === 1 ? "" : "s"}
                            </Badge>
                          ) : null}
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ol>
            </div>

            <div className="rounded-lg border border-border-subtle bg-subtle/40 p-4 lg:col-span-7">
              {!selectedSummary ? (
                <EmptyState
                  title="Select a revision"
                  description="Choose any revision on the timeline to inspect linked source files, plates, preflight checks, exports, and activity."
                />
              ) : detailLoading && !detail ? (
                <SkeletonCard rows={4} label="Loading revision details..." />
              ) : detailError && !detail ? (
                <ErrorState
                  title="Could not load revision details"
                  message={detailError}
                  onRetry={() => setSelectedRevisionId(selectedSummary.id)}
                />
              ) : detail ? (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border-subtle pb-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="font-mono text-base font-semibold text-ink">
                          Revision #{detail.revision.revision_number}
                        </h3>
                        <Badge variant="neutral">
                          {formatChangeLabel(detail.revision.change_type)}
                        </Badge>
                        {detail.revision.is_current ? (
                          <Badge variant="accent">Current Active</Badge>
                        ) : null}
                        {detail.revision.is_working_draft ? (
                          <Badge variant="warning">Uncommitted Draft</Badge>
                        ) : null}
                      </div>
                      <p className="mt-1 text-sm text-ink-secondary">
                        {detail.revision.change_summary}
                      </p>
                      {detail.revision.notes ? (
                        <p className="mt-1 text-xs italic text-muted">
                          Note: {detail.revision.notes}
                        </p>
                      ) : null}
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {canRestore &&
                      detail.revision.can_restore &&
                      !detail.revision.is_current ? (
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => {
                            setRestoreTarget(detail.revision);
                            setRestoreNotes("");
                          }}
                        >
                          Restore as New Revision
                        </Button>
                      ) : canRestore && detail.revision.is_working_draft ? (
                        <Badge variant="warning">Save or discard draft before restoring</Badge>
                      ) : detail.revision.is_current ? (
                        <Badge variant="success">Active Workspace Revision</Badge>
                      ) : null}
                    </div>
                  </div>

                  <dl className="grid gap-3 text-xs sm:grid-cols-2">
                    <div className="rounded-md border border-border-subtle bg-surface p-3">
                      <dt className="font-semibold uppercase tracking-wider text-muted">
                        Creator & Timestamp
                      </dt>
                      <dd className="mt-1 text-sm text-ink">
                        {detail.revision.created_by?.full_name ??
                          detail.revision.created_by?.email ??
                          "Workspace system"}
                      </dd>
                      <dd className="mt-0.5 font-mono text-[11px] text-muted">
                        {formatTimestamp(detail.revision.created_at)}
                      </dd>
                    </div>

                    <div className="rounded-md border border-border-subtle bg-surface p-3">
                      <dt className="font-semibold uppercase tracking-wider text-muted">
                        Source Artwork Reference
                      </dt>
                      {detail.source_asset ? (
                        <>
                          <dd className="mt-1 text-sm font-medium text-ink">
                            {detail.source_asset.original_filename}
                          </dd>
                          <dd className="mt-0.5 font-mono text-[11px] text-muted">
                            {detail.source_asset.width ?? "?"}×{detail.source_asset.height ?? "?"}px
                            {" · "}SHA {detail.source_asset.checksum_sha256.slice(0, 12)}
                          </dd>
                        </>
                      ) : (
                        <dd className="mt-1 text-sm text-muted">No source artwork attached</dd>
                      )}
                    </div>

                    <div className="rounded-md border border-border-subtle bg-surface p-3">
                      <dt className="font-semibold uppercase tracking-wider text-muted">
                        Palette & Algorithm
                      </dt>
                      {detail.palette ? (
                        <>
                          <dd className="mt-1 text-sm font-medium text-ink">
                            {detail.palette.name} ({detail.palette.colour_count} colours)
                          </dd>
                          <dd className="mt-0.5 text-[11px] text-muted">
                            Mode: {detail.palette.analysis_mode} ·{" "}
                            {detail.palette.is_confirmed ? "Confirmed" : "Draft"} · v
                            {detail.palette.algorithm_version}
                          </dd>
                        </>
                      ) : (
                        <dd className="mt-1 text-sm text-muted">
                          {detail.revision.algorithm_name
                            ? `${detail.revision.algorithm_name} (v${detail.revision.algorithm_version ?? "1.0"})`
                            : "No palette snapshot linked"}
                        </dd>
                      )}
                    </div>

                    <div className="rounded-md border border-border-subtle bg-surface p-3">
                      <dt className="font-semibold uppercase tracking-wider text-muted">
                        Preflight & Exports
                      </dt>
                      <dd className="mt-1 flex flex-wrap items-center gap-2 text-sm text-ink">
                        <span>{detail.preflight_reports.length} preflight</span>
                        {detail.revision.latest_preflight_status ? (
                          <Badge variant={preflightVariant(detail.revision.latest_preflight_status)}>
                            {detail.revision.latest_preflight_status.toUpperCase()}
                          </Badge>
                        ) : null}
                        <span>· {detail.exports.length} exports</span>
                      </dd>
                      <dd className="mt-0.5 text-[11px] text-muted">
                        {detail.edit_operations.length} recorded plate edit
                        {detail.edit_operations.length === 1 ? "" : "s"}
                      </dd>
                    </div>
                  </dl>

                  {detail.plates.length > 0 ? (
                    <div className="rounded-md border border-border-subtle bg-surface p-3">
                      <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-muted">
                        <span>Separation Plates ({detail.plates.length})</span>
                        {detail.canvas_width && detail.canvas_height ? (
                          <span className="font-mono">
                            {detail.canvas_width}×{detail.canvas_height}px
                          </span>
                        ) : null}
                      </div>
                      <ul className="mt-2 flex flex-wrap gap-2">
                        {detail.plates.map((plate) => (
                          <li
                            key={plate.id}
                            className="inline-flex items-center gap-1.5 rounded border border-border-subtle bg-subtle px-2 py-1 text-xs text-ink"
                          >
                            <span
                              className="h-3 w-3 rounded-sm border border-border"
                              style={{ backgroundColor: plate.colour_hex }}
                              aria-hidden="true"
                            />
                            <span className="font-medium">{plate.name}</span>
                            <span className="font-mono text-[11px] text-muted">
                              {plate.colour_hex}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}

                  <div className="rounded-md border border-border-subtle bg-surface p-3">
                    <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">
                      Revision Activity Events ({detail.activity_events.length})
                    </h4>
                    <ActivityTimeline
                      events={detail.activity_events}
                      emptyTitle="No standalone audit events linked to this revision"
                      emptyDescription="Job-wide events also appear in the main Job Activity feed."
                      showLinks={false}
                    />
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        )}
      </CardContent>

      <ConfirmDialog
        open={restoreTarget !== null}
        onCancel={() => {
          if (!restoring) {
            setRestoreTarget(null);
            setRestoreNotes("");
          }
        }}
        onConfirm={() => void handleConfirmRestore()}
        tone="primary"
        loading={restoring}
        title={
          restoreTarget
            ? `Restore Revision #${restoreTarget.revision_number} as a New Revision?`
            : "Restore Historical Revision"
        }
        confirmLabel="Restore as New Revision"
        description={
          <div className="space-y-3">
            <p>
              Restoring creates a <strong>new active revision</strong> copied from Rev #
              {restoreTarget?.revision_number}. All newer revisions and previously saved artwork
              remain completely intact in job history.
            </p>
            <Input
              id="restore-revision-notes"
              label="Restoration note (optional)"
              value={restoreNotes}
              onChange={(e) => setRestoreNotes(e.target.value)}
              placeholder="e.g. Revert plate edit after client feedback"
              maxLength={500}
            />
          </div>
        }
      />
    </Card>
  );
}
