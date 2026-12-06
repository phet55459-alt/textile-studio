"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import {
  EmptyState,
  ErrorState,
  SkeletonCard,
  SkeletonTable,
  TruncatedText,
} from "@/components/feedback/states";
import { PageHeader } from "@/components/layout/page-header";
import { ProtectedGate } from "@/components/protected-gate";
import { CountUp, SpotlightCard } from "@/components/react-bits";
import { Badge } from "@/components/ui/badge";
import { Button, ButtonLink } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { FolderIcon, PlusIcon, RefreshIcon } from "@/components/ui/icons";
import { DataTable, type TableColumn } from "@/components/ui/table";
import { Tabs } from "@/components/ui/tabs";
import { useAuth } from "@/features/auth/auth-context";
import { ActivityTimeline } from "@/features/projects/activity-feed";
import {
  formatTimestamp,
  formatWorkflowLabel,
  JOB_STATUS_META,
  PROJECT_STATUS_META,
} from "@/features/projects/formatters";
import { ProjectFormDialog } from "@/features/projects/project-form-dialog";
import { ApiClientError, getDashboardSummary } from "@/services/api-client";
import type { DashboardSummary, JobSummary, ProjectSummary } from "@/types/api";

function DashboardContent() {
  const router = useRouter();
  const { activeOrganization, workspaceRevision, hasPermission } = useAuth();
  const orgId = activeOrganization?.organization_id ?? null;
  const canCreateProject = hasPermission("project:create");

  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);

  const loadDashboard = useCallback(async () => {
    if (!orgId) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await getDashboardSummary(orgId);
      setSummary(data);
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Unable to load workspace dashboard summary."
      );
    } finally {
      setLoading(false);
    }
  }, [orgId]);

  useEffect(() => {
    if (workspaceRevision < 0) {
      return;
    }
    void loadDashboard();
  }, [loadDashboard, workspaceRevision]);

  const jobColumns: TableColumn<JobSummary>[] = [
    {
      key: "name",
      header: "Job",
      render: (job) => (
        <div className="min-w-0">
          <Link
            href={`/jobs/${job.id}`}
            className="font-medium text-ink underline-offset-4 hover:text-accent-text hover:underline"
          >
            <TruncatedText text={job.name} />
          </Link>
          {job.customer_reference && (
            <p className="font-mono text-xs text-muted">{job.customer_reference}</p>
          )}
        </div>
      ),
    },
    {
      key: "project",
      header: "Project",
      render: (job) => (
        <Link
          href={`/projects/${job.project_id}`}
          className="text-xs font-medium text-ink-secondary hover:text-accent-text hover:underline"
        >
          <TruncatedText text={job.project_name} className="max-w-[14rem]" />
        </Link>
      ),
    },
    {
      key: "workflow",
      header: "Workflow",
      render: (job) => (
        <span className="whitespace-nowrap text-xs text-muted">
          {formatWorkflowLabel(job.workflow_type)}
        </span>
      ),
    },
    {
      key: "assignee",
      header: "Assignee",
      render: (job) => (
        <span className="text-xs text-ink-secondary">
          {job.assigned_to?.full_name ?? "Unassigned"}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (job) => {
        const meta = JOB_STATUS_META[job.status];
        return (
          <Badge variant={meta.variant} dot>
            {meta.label}
          </Badge>
        );
      },
    },
    {
      key: "updated",
      header: "Updated",
      align: "right",
      render: (job) => (
        <time dateTime={job.updated_at} className="whitespace-nowrap font-mono text-xs text-muted">
          {formatTimestamp(job.updated_at)}
        </time>
      ),
    },
  ];

  const countInProgress =
    (summary?.counts.jobs_by_status["draft"] ?? 0) +
    (summary?.counts.jobs_by_status["processing"] ?? 0);
  const countNeedsReview = summary?.counts.jobs_by_status["needs_review"] ?? 0;
  const countApprovedOrExported =
    (summary?.counts.jobs_by_status["approved"] ?? 0) +
    (summary?.counts.jobs_by_status["exported"] ?? 0);

  return (
    <div className="space-y-5">
      <PageHeader
        title={activeOrganization?.organization_name ?? "Workspace Dashboard"}
        description="Live project collections, active prepress jobs, review queues, and workspace activity."
        meta={
          activeOrganization && (
            <>
              <Badge variant="accent">{activeOrganization.role_name}</Badge>
              <Badge variant="neutral" monospace>
                {activeOrganization.organization_slug}
              </Badge>
            </>
          )
        }
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
              onClick={() => void loadDashboard()}
              disabled={loading}
            >
              Refresh
            </Button>
            <ButtonLink href="/projects" variant="outline" size="sm">
              View all projects
            </ButtonLink>
            {canCreateProject && (
              <Button
                variant="primary"
                size="sm"
                leftIcon={<PlusIcon className="h-3.5 w-3.5" />}
                onClick={() => setCreateOpen(true)}
              >
                New project
              </Button>
            )}
          </>
        }
      />

      {loading && (
        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <SkeletonCard rows={1} />
            <SkeletonCard rows={1} />
            <SkeletonCard rows={1} />
            <SkeletonCard rows={1} />
          </div>
          <SkeletonTable rows={4} />
        </div>
      )}

      {!loading && error && (
        <ErrorState
          title="Failed to load workspace dashboard"
          message={error}
          onRetry={() => void loadDashboard()}
        />
      )}

      {!loading && !error && summary && (
        <>
          <div className="grid gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
            <SpotlightCard spotlightColor="#3979D8">
              <CardContent compact className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-wider text-muted">
                    Active Projects
                  </p>
                  <span className="h-2 w-2 rounded-full bg-accent-text" aria-hidden="true" />
                </div>
                <p className="text-2xl font-semibold tabular-nums text-ink">
                  <CountUp to={summary.counts.active_projects} trigger="load" duration={0.45} />
                </p>
                <p className="text-xs text-muted">{summary.counts.archived_projects} archived</p>
              </CardContent>
            </SpotlightCard>

            <SpotlightCard spotlightColor="#3979D8">
              <CardContent compact className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-wider text-muted">
                    Total Jobs
                  </p>
                  <span className="h-2 w-2 rounded-full bg-blue-400" aria-hidden="true" />
                </div>
                <p className="text-2xl font-semibold tabular-nums text-ink">
                  <CountUp to={summary.counts.total_jobs} trigger="load" duration={0.45} />
                </p>
                <p className="text-xs text-muted">
                  Across {summary.counts.total_projects} project
                  {summary.counts.total_projects === 1 ? "" : "s"}
                </p>
              </CardContent>
            </SpotlightCard>

            <SpotlightCard spotlightColor="#F59E0B">
              <CardContent compact className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-wider text-muted">
                    Draft &amp; Processing
                  </p>
                  <span className="h-2 w-2 rounded-full bg-amber-400" aria-hidden="true" />
                </div>
                <p className="text-2xl font-semibold tabular-nums text-ink">
                  <CountUp to={countInProgress} trigger="load" duration={0.45} />
                </p>
                <p className="text-xs text-muted">
                  {summary.counts.jobs_by_status["draft"] ?? 0} draft ·{" "}
                  {summary.counts.jobs_by_status["processing"] ?? 0} processing
                </p>
              </CardContent>
            </SpotlightCard>

            <SpotlightCard spotlightColor="#10B981">
              <CardContent compact className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-wider text-muted">
                    Review &amp; Approved
                  </p>
                  <span className="h-2 w-2 rounded-full bg-emerald-400" aria-hidden="true" />
                </div>
                <p className="text-2xl font-semibold tabular-nums text-ink">
                  <CountUp
                    to={countNeedsReview + countApprovedOrExported}
                    trigger="load"
                    duration={0.45}
                  />
                </p>
                <p className="text-xs text-muted">
                  {countNeedsReview} awaiting review · {countApprovedOrExported} ready
                </p>
              </CardContent>
            </SpotlightCard>
          </div>

          {summary.counts.total_projects === 0 ? (
            <EmptyState
              icon={<FolderIcon className="h-4 w-4" />}
              title="Welcome to your textile prepress workspace"
              description={
                canCreateProject
                  ? "No projects exist in this organization yet. Create your first project to organize customer jobs, track status transitions, and collaborate across prepress roles."
                  : "No projects exist in this organization yet. Ask an Owner, Designer, or Prepress Operator to create the first project."
              }
              action={
                canCreateProject ? (
                  <Button
                    variant="primary"
                    leftIcon={<PlusIcon className="h-4 w-4" />}
                    onClick={() => setCreateOpen(true)}
                  >
                    Create first project
                  </Button>
                ) : (
                  <ButtonLink href="/projects" variant="outline">
                    Open projects directory
                  </ButtonLink>
                )
              }
            />
          ) : (
            <Tabs
              label="Dashboard views"
              items={[
                {
                  id: "overview",
                  label: "Overview",
                  badge: <Badge variant="neutral">{summary.counts.total_jobs}</Badge>,
                  content: (
                    <div className="grid gap-5 xl:grid-cols-3">
                      <Card className="xl:col-span-2">
                        <CardHeader
                          title="Recent Production Jobs"
                          description="Latest updated jobs across your active and archived projects."
                          actions={
                            <ButtonLink href="/projects" size="sm" variant="ghost">
                              Browse projects
                            </ButtonLink>
                          }
                        />
                        <CardContent>
                          <DataTable
                            caption="Recent production jobs"
                            dense
                            columns={jobColumns}
                            rows={summary.recent_jobs}
                            getRowKey={(job) => job.id}
                            emptyState={
                              <EmptyState
                                title="No jobs created yet"
                                description="Open a project to create your first production job."
                                action={
                                  <ButtonLink href="/projects" variant="outline" size="sm">
                                    Open projects
                                  </ButtonLink>
                                }
                              />
                            }
                          />
                        </CardContent>
                      </Card>

                      <div className="space-y-5">
                        <Card>
                          <CardHeader
                            title="Awaiting Review"
                            description="Jobs currently queued in Needs Review."
                            actions={
                              <Badge variant={countNeedsReview > 0 ? "warning" : "neutral"}>
                                {countNeedsReview}
                              </Badge>
                            }
                          />
                          <CardContent compact>
                            {summary.awaiting_review_jobs.length === 0 ? (
                              <p className="text-sm text-muted">
                                No jobs are waiting for approval right now.
                              </p>
                            ) : (
                              <ul className="divide-y divide-border-subtle">
                                {summary.awaiting_review_jobs.map((job) => (
                                  <li key={job.id} className="py-2.5 first:pt-0 last:pb-0">
                                    <Link
                                      href={`/jobs/${job.id}`}
                                      className="block text-sm font-medium text-ink hover:text-accent-text hover:underline"
                                    >
                                      <TruncatedText text={job.name} />
                                    </Link>
                                    <p className="mt-0.5 text-xs text-muted">
                                      {job.project_name} ·{" "}
                                      {job.assigned_to?.full_name ?? "Unassigned"}
                                    </p>
                                  </li>
                                ))}
                              </ul>
                            )}
                          </CardContent>
                        </Card>

                        <Card>
                          <CardHeader
                            title="Recent Projects"
                            actions={
                              <ButtonLink href="/projects" size="sm" variant="ghost">
                                All ({summary.counts.total_projects})
                              </ButtonLink>
                            }
                          />
                          <CardContent compact>
                            <ul className="divide-y divide-border-subtle">
                              {summary.recent_projects.map((proj: ProjectSummary) => {
                                const st = PROJECT_STATUS_META[proj.status];
                                return (
                                  <li
                                    key={proj.id}
                                    className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                                  >
                                    <div className="min-w-0 flex-1">
                                      <Link
                                        href={`/projects/${proj.id}`}
                                        className="block text-sm font-medium text-ink hover:text-accent-text hover:underline"
                                      >
                                        <TruncatedText text={proj.name} />
                                      </Link>
                                      <p className="text-xs text-muted">
                                        {proj.job_count} job{proj.job_count === 1 ? "" : "s"}
                                        {proj.customer_reference
                                          ? ` · ${proj.customer_reference}`
                                          : ""}
                                      </p>
                                    </div>
                                    <Badge variant={st.variant}>{st.label}</Badge>
                                  </li>
                                );
                              })}
                            </ul>
                          </CardContent>
                        </Card>
                      </div>
                    </div>
                  ),
                },
                {
                  id: "activity",
                  label: "Recent Activity",
                  badge: <Badge variant="neutral">{summary.recent_activity.length}</Badge>,
                  content: (
                    <Card>
                      <CardHeader
                        title="Workspace Activity Log"
                        description="Audited project creation, edits, job status updates, and archive actions."
                      />
                      <CardContent>
                        <ActivityTimeline events={summary.recent_activity} />
                      </CardContent>
                    </Card>
                  ),
                },
                {
                  id: "permissions",
                  label: "Role & Access",
                  badge: <Badge variant="accent">{activeOrganization?.role_name}</Badge>,
                  content: (
                    <Card>
                      <CardHeader
                        title="Active Role Capabilities"
                        description="Server-enforced permissions currently granted to your session."
                      />
                      <CardContent className="flex flex-wrap gap-1.5">
                        {(activeOrganization?.permissions ?? []).map((perm) => (
                          <Badge key={perm} variant="neutral" monospace>
                            {perm}
                          </Badge>
                        ))}
                      </CardContent>
                    </Card>
                  ),
                },
              ]}
            />
          )}
        </>
      )}

      {orgId && (
        <ProjectFormDialog
          open={createOpen}
          onClose={() => setCreateOpen(false)}
          organizationId={orgId}
          onSaved={(saved) => {
            router.push(`/projects/${saved.id}`);
          }}
        />
      )}
    </div>
  );
}

export default function DashboardPage() {
  return (
    <ProtectedGate requiredPermission="org:dashboard:view">
      <DashboardContent />
    </ProtectedGate>
  );
}
