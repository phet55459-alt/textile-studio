"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { ErrorState, SkeletonCard } from "@/components/feedback/states";
import { PageHeader } from "@/components/layout/page-header";
import { ProtectedGate } from "@/components/protected-gate";
import { WorkflowStepper, type WorkflowStepItem } from "@/components/react-bits";
import { Badge } from "@/components/ui/badge";
import { Button, ButtonLink } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { ArrowRightIcon, EditIcon, TrashIcon } from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import { ActivityTimeline } from "@/features/projects/activity-feed";
import { ArtworkPanel } from "@/features/projects/artwork-panel";
import { ExportPanel } from "@/features/projects/export-panel";
import { PalettePanel } from "@/features/projects/palette-panel";
import { RevisionHistoryPanel } from "@/features/projects/revision-history-panel";
import { SeparationPanel } from "@/features/projects/separation-panel";
import {
  formatJobStatusLabel,
  formatTimestamp,
  formatWorkflowLabel,
  JOB_STATUS_META,
} from "@/features/projects/formatters";
import { JobFormDialog } from "@/features/projects/job-form-dialog";
import {
  ApiClientError,
  deleteJob,
  getJob,
  listJobActivity,
  updateJob,
} from "@/services/api-client";
import type { ActivityEventItem, JobDetail, JobStatus } from "@/types/api";

function getTransitionButtonLabel(current: JobStatus, target: JobStatus): string {
  if (target === "processing") {
    return "Start Processing";
  }
  if (target === "needs_review") {
    return "Submit for Review";
  }
  if (target === "approved") {
    return "Approve Job";
  }
  if (target === "exported") {
    return "Mark Exported";
  }
  if (target === "archived") {
    return "Archive Job";
  }
  if (target === "draft") {
    return current === "needs_review" ? "Request Changes (Draft)" : "Return to Draft";
  }
  return formatJobStatusLabel(target);
}

function JobDetailContent() {
  const params = useParams<{ jobId: string }>();
  const jobId = typeof params.jobId === "string" ? params.jobId : "";
  const router = useRouter();
  const toast = useToast();
  const { activeOrganization, workspaceRevision, hasPermission } = useAuth();
  const orgId = activeOrganization?.organization_id ?? null;

  const canEditJob = hasPermission("project:update");
  const canDeleteJob = hasPermission("org:settings:manage");
  const canUploadArtwork = hasPermission("artwork:upload");
  const canViewArtwork = hasPermission("artwork:view");
  const canAnalyzePalette = hasPermission("analysis:run");
  const canGenerateSeparations = hasPermission("separation:generate");
  const canEditPlates = hasPermission("plate:edit");
  const canRunPreflight = hasPermission("preflight:run");
  const canCreateExport = hasPermission("export:create");
  const canDownloadExport = hasPermission("export:download");
  const canRestoreRevision = hasPermission("revision:save");

  const [job, setJob] = useState<JobDetail | null>(null);
  const [activity, setActivity] = useState<ActivityEventItem[]>([]);
  const [paletteSyncVersion, setPaletteSyncVersion] = useState(0);
  const [hasUnsavedEditorChanges, setHasUnsavedEditorChanges] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [statusReason, setStatusReason] = useState("");
  const [transitioningTo, setTransitioningTo] = useState<JobStatus | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const loadJobData = useCallback(async () => {
    if (!orgId || !jobId) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [detail, events] = await Promise.all([
        getJob(orgId, jobId),
        listJobActivity(orgId, jobId),
      ]);
      setJob(detail);
      setActivity(events);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load production job.");
    } finally {
      setLoading(false);
    }
  }, [jobId, orgId]);

  useEffect(() => {
    if (workspaceRevision < 0) {
      return;
    }
    void loadJobData();
  }, [loadJobData, workspaceRevision]);

  async function handleTransition(targetStatus: JobStatus) {
    if (!orgId || !job) {
      return;
    }
    setTransitioningTo(targetStatus);
    try {
      const updated = await updateJob(orgId, job.id, {
        status: targetStatus,
        status_reason: statusReason.trim() || null,
      });
      setJob(updated);
      setStatusReason("");
      toast.success(`Job status updated to ${formatJobStatusLabel(updated.status)}.`);
      const events = await listJobActivity(orgId, job.id);
      setActivity(events);
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to transition job status.");
    } finally {
      setTransitioningTo(null);
    }
  }

  async function handleDelete() {
    if (!orgId || !job) {
      return;
    }
    setDeleting(true);
    try {
      await deleteJob(orgId, job.id);
      toast.success(`Deleted job "${job.name}".`);
      router.replace(`/projects/${job.project_id}`);
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to delete job.");
      setDeleting(false);
    }
  }

  const refreshActivity = useCallback(async () => {
    setPaletteSyncVersion((v) => v + 1);
    if (!orgId || !jobId) {
      return;
    }
    try {
      const events = await listJobActivity(orgId, jobId);
      setActivity(events);
    } catch {
      // Ignore transient activity refresh errors after successful mutation.
    }
  }, [jobId, orgId]);

  async function handleArtworkUpdated(updatedJob: JobDetail, includeActivity = false) {
    setJob(updatedJob);
    if (includeActivity) {
      await refreshActivity();
    }
  }

  if (loading) {
    return (
      <div className="space-y-4">
        <SkeletonCard rows={3} label="Loading production job..." />
        <SkeletonCard rows={4} label="Loading job workflow and activity..." />
      </div>
    );
  }

  if (error || !job) {
    return (
      <ErrorState
        title="Unable to load job"
        message={error ?? "Job was not found."}
        onRetry={() => void loadJobData()}
        actions={
          <ButtonLink href="/projects" size="sm" variant="outline">
            Back to projects
          </ButtonLink>
        }
      />
    );
  }

  const statusMeta = JOB_STATUS_META[job.status];
  const hasSource = Boolean(job.source_asset);
  const pastDraft = job.status !== "draft";
  const isReviewOrLater =
    job.status === "needs_review" || job.status === "approved" || job.status === "exported";
  const isApprovedOrExported = job.status === "approved" || job.status === "exported";
  const isExported = job.status === "exported";

  const pipelineSteps: WorkflowStepItem[] = [
    {
      id: "intake",
      label: "Source Intake",
      detail: hasSource ? `${job.source_asset?.width ?? "?"}×${job.source_asset?.height ?? "?"}` : "Attach artwork",
      status: hasSource ? "complete" : "active",
    },
    {
      id: "palette",
      label: "Colour Palette",
      detail: pastDraft ? "Indexed" : hasSource ? "Extract swatches" : "Pending artwork",
      status: !hasSource ? "upcoming" : pastDraft ? "complete" : "active",
    },
    {
      id: "separate",
      label: "Plate Separation",
      detail: isReviewOrLater ? "Masks ready" : job.status === "processing" ? "Editing / processing" : "Generate masks",
      status: isReviewOrLater
        ? "complete"
        : job.status === "processing"
          ? "active"
          : "upcoming",
    },
    {
      id: "review",
      label: "QC Review",
      detail: isApprovedOrExported ? "Approved" : job.status === "needs_review" ? "In review" : "Approval gate",
      status: isApprovedOrExported
        ? "complete"
        : job.status === "needs_review"
          ? "active"
          : "upcoming",
    },
    {
      id: "export",
      label: "Deliverables",
      detail: isExported ? "Packaged" : isApprovedOrExported ? "Ready to package" : "Preflight + PSD/ZIP",
      status: isExported ? "complete" : job.status === "approved" ? "active" : "upcoming",
    },
  ];

  return (
    <div className="space-y-5">
      <PageHeader
        title={job.name}
        description={job.notes ?? "No prepress notes recorded for this job yet."}
        breadcrumbs={[
          { label: "Dashboard", href: "/dashboard" },
          { label: "Projects", href: "/projects" },
          { label: job.project_name, href: `/projects/${job.project_id}` },
          { label: job.name },
        ]}
        meta={
          <>
            <Badge variant={statusMeta.variant} dot>
              {statusMeta.label}
            </Badge>
            <Badge variant="neutral">{formatWorkflowLabel(job.workflow_type)}</Badge>
            {job.customer_reference && (
              <Badge variant="neutral" monospace>
                {job.customer_reference}
              </Badge>
            )}
          </>
        }
        actions={
          <>
            {canEditJob && (
              <Button
                size="sm"
                variant="outline"
                leftIcon={<EditIcon className="h-3.5 w-3.5" />}
                onClick={() => setEditOpen(true)}
              >
                Edit job
              </Button>
            )}
            {canDeleteJob && (
              <Button
                size="sm"
                variant="danger"
                leftIcon={<TrashIcon className="h-3.5 w-3.5" />}
                onClick={() => setDeleteOpen(true)}
              >
                Delete
              </Button>
            )}
          </>
        }
      />

      <WorkflowStepper steps={pipelineSteps} />

      <div className="grid gap-5 lg:grid-cols-3">
        <div className="space-y-5 lg:col-span-2">
          <Card>
            <CardHeader
              title="Workflow Status & Transitions"
              description="Status transitions are validated server-side against your organization role and current stage."
              actions={
                <Badge variant={statusMeta.variant} dot>
                  Current: {statusMeta.label}
                </Badge>
              }
            />
            <CardContent className="space-y-4">
              {job.allowed_next_statuses.length > 0 ? (
                <>
                  <Input
                    name="status_reason"
                    label="Transition note (optional)"
                    placeholder="Optional note recorded in the job activity log..."
                    maxLength={500}
                    value={statusReason}
                    onChange={(e) => setStatusReason(e.target.value)}
                  />
                  <div className="flex flex-wrap gap-2">
                    {job.allowed_next_statuses.map((nextStatus) => {
                      const variant =
                        nextStatus === "approved"
                          ? "primary"
                          : nextStatus === "archived"
                            ? "ghost"
                            : "outline";
                      return (
                        <Button
                          key={nextStatus}
                          variant={variant}
                          size="sm"
                          loading={transitioningTo === nextStatus}
                          disabled={transitioningTo !== null && transitioningTo !== nextStatus}
                          rightIcon={<ArrowRightIcon className="h-3.5 w-3.5" />}
                          onClick={() => void handleTransition(nextStatus)}
                        >
                          {getTransitionButtonLabel(job.status, nextStatus)}
                        </Button>
                      );
                    })}
                  </div>
                </>
              ) : (
                <p className="text-sm text-muted">
                  No status transitions are permitted for your role ({activeOrganization?.role_name}
                  ) from <strong className="text-ink">{statusMeta.label}</strong>.
                </p>
              )}
            </CardContent>
          </Card>

          {orgId && (
            <>
              <ArtworkPanel
                organizationId={orgId}
                job={job}
                canUpload={canUploadArtwork}
                canView={canViewArtwork}
                onJobUpdated={(updated, refreshAct) =>
                  void handleArtworkUpdated(updated, refreshAct)
                }
              />
              <PalettePanel
                organizationId={orgId}
                job={job}
                canAnalyze={canAnalyzePalette}
                canView={canViewArtwork}
                onActivityRefresh={refreshActivity}
              />
            </>
          )}
        </div>

        <div className="space-y-5">
          <Card>
            <CardHeader title="Job Metadata" />
            <CardContent compact>
              <dl className="space-y-3 text-sm">
                <div>
                  <dt className="text-xs font-semibold uppercase tracking-wider text-muted">
                    Parent Project
                  </dt>
                  <dd className="mt-0.5">
                    <Link
                      href={`/projects/${job.project_id}`}
                      className="font-medium text-ink underline-offset-4 hover:text-accent-text hover:underline"
                    >
                      {job.project_name}
                    </Link>
                  </dd>
                </div>

                <div>
                  <dt className="text-xs font-semibold uppercase tracking-wider text-muted">
                    Created By
                  </dt>
                  <dd className="mt-0.5 text-ink">
                    {job.created_by?.full_name ?? "Workspace member"}
                  </dd>
                </div>

                <div>
                  <dt className="text-xs font-semibold uppercase tracking-wider text-muted">
                    Assigned To
                  </dt>
                  <dd className="mt-0.5 text-ink">
                    {job.assigned_to ? (
                      <span>
                        {job.assigned_to.full_name}{" "}
                        <span className="text-xs text-muted">({job.assigned_to.email})</span>
                      </span>
                    ) : (
                      <span className="text-muted">Unassigned</span>
                    )}
                  </dd>
                </div>

                <div className="grid grid-cols-2 gap-3 border-t border-border-subtle pt-3">
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wider text-muted">
                      Created
                    </dt>
                    <dd className="mt-0.5">
                      <time dateTime={job.created_at} className="font-mono text-xs text-ink">
                        {formatTimestamp(job.created_at)}
                      </time>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold uppercase tracking-wider text-muted">
                      Updated
                    </dt>
                    <dd className="mt-0.5">
                      <time dateTime={job.updated_at} className="font-mono text-xs text-ink">
                        {formatTimestamp(job.updated_at)}
                      </time>
                    </dd>
                  </div>
                </div>
              </dl>
            </CardContent>
          </Card>

          <Card>
            <CardHeader
              title="Job Activity"
              actions={<Badge variant="neutral">{activity.length}</Badge>}
            />
            <CardContent compact>
              <ActivityTimeline events={activity} showLinks={false} />
            </CardContent>
          </Card>
        </div>
      </div>

      {orgId && (
        <>
          <SeparationPanel
            organizationId={orgId}
            job={job}
            canGenerateSeparations={canGenerateSeparations}
            canEditPlates={canEditPlates}
            canView={canViewArtwork}
            paletteSyncVersion={paletteSyncVersion}
            onActivityRefresh={refreshActivity}
            onUnsavedChangesChange={setHasUnsavedEditorChanges}
          />
          <ExportPanel
            organizationId={orgId}
            job={job}
            canRunPreflight={canRunPreflight}
            canCreateExport={canCreateExport}
            canDownloadExport={canDownloadExport}
            canView={canViewArtwork}
            hasUnsavedEditorChanges={hasUnsavedEditorChanges}
            syncVersion={paletteSyncVersion}
            onActivityRefresh={refreshActivity}
          />
          <RevisionHistoryPanel
            organizationId={orgId}
            job={job}
            canView={canViewArtwork}
            canRestore={canRestoreRevision}
            syncVersion={paletteSyncVersion}
            onRevisionRestored={() => {
              setHasUnsavedEditorChanges(false);
              setPaletteSyncVersion((v) => v + 1);
              void loadJobData();
            }}
          />
        </>
      )}

      {orgId && (
        <JobFormDialog
          open={editOpen}
          onClose={() => setEditOpen(false)}
          organizationId={orgId}
          projectId={job.project_id}
          job={job}
          onSaved={() => {
            void loadJobData();
          }}
        />
      )}

      <ConfirmDialog
        open={deleteOpen}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() => void handleDelete()}
        loading={deleting}
        tone="danger"
        title="Permanently delete job?"
        description={`Deleting "${job.name}" permanently removes this job and its revision history.`}
        confirmLabel="Delete permanently"
      />
    </div>
  );
}

export default function JobDetailPage() {
  return (
    <ProtectedGate requiredPermission="project:view">
      <JobDetailContent />
    </ProtectedGate>
  );
}
