"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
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
import { Badge } from "@/components/ui/badge";
import { Button, ButtonLink } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { ArchiveIcon, EditIcon, FileIcon, PlusIcon, TrashIcon } from "@/components/ui/icons";
import { DataTable, type TableColumn } from "@/components/ui/table";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import { ActivityTimeline } from "@/features/projects/activity-feed";
import {
  formatTimestamp,
  formatWorkflowLabel,
  JOB_STATUS_META,
  PROJECT_STATUS_META,
} from "@/features/projects/formatters";
import { JobFormDialog } from "@/features/projects/job-form-dialog";
import { ProjectFormDialog } from "@/features/projects/project-form-dialog";
import { useDocumentTitle } from "@/lib/use-document-title";
import {
  ApiClientError,
  deleteProject,
  getProject,
  listProjectActivity,
  updateProject,
} from "@/services/api-client";
import type { ActivityEventItem, JobSummary, ProjectDetail, ProjectStatus } from "@/types/api";

function ProjectDetailContent() {
  const params = useParams<{ projectId: string }>();
  const projectId = typeof params.projectId === "string" ? params.projectId : "";
  const router = useRouter();
  const toast = useToast();
  const { activeOrganization, workspaceRevision, hasPermission } = useAuth();
  const orgId = activeOrganization?.organization_id ?? null;

  const canCreateJob = hasPermission("project:create");
  const canUpdateProject = hasPermission("project:update");
  const canDeleteProject = hasPermission("org:settings:manage");

  const [project, setProject] = useState<ProjectDetail | null>(null);
  useDocumentTitle(project?.name ?? "Collection");
  const [activity, setActivity] = useState<ActivityEventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [editOpen, setEditOpen] = useState(false);
  const [newJobOpen, setNewJobOpen] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [mutating, setMutating] = useState(false);

  const loadProjectData = useCallback(async () => {
    if (!orgId || !projectId) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [detail, events] = await Promise.all([
        getProject(orgId, projectId),
        listProjectActivity(orgId, projectId),
      ]);
      setProject(detail);
      setActivity(events);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load project.");
    } finally {
      setLoading(false);
    }
  }, [orgId, projectId]);

  useEffect(() => {
    if (workspaceRevision < 0) {
      return;
    }
    void loadProjectData();
  }, [loadProjectData, workspaceRevision]);

  async function handleArchiveToggle() {
    if (!orgId || !project) {
      return;
    }
    const nextStatus: ProjectStatus = project.status === "archived" ? "active" : "archived";
    setMutating(true);
    try {
      await updateProject(orgId, project.id, { status: nextStatus });
      toast.success(
        nextStatus === "archived"
          ? `Archived "${project.name}".`
          : `Restored "${project.name}" to Active.`
      );
      setArchiveOpen(false);
      await loadProjectData();
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to update project.");
    } finally {
      setMutating(false);
    }
  }

  async function handleDelete() {
    if (!orgId || !project) {
      return;
    }
    setMutating(true);
    try {
      await deleteProject(orgId, project.id);
      toast.success(`Deleted project "${project.name}".`);
      router.replace("/projects");
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to delete project.");
      setMutating(false);
    }
  }

  const jobColumns: TableColumn<JobSummary>[] = [
    {
      key: "name",
      header: "Job",
      render: (job) => (
        <div className="min-w-0 max-w-md">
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
      key: "workflow",
      header: "Workflow",
      render: (job) => (
        <span className="whitespace-nowrap text-xs text-ink-secondary">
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
      key: "assets",
      header: "Assets",
      align: "center",
      render: (job) => <span className="font-mono text-xs text-muted">{job.asset_count}</span>,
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
    {
      key: "open",
      header: "",
      align: "right",
      render: (job) => (
        <ButtonLink href={`/jobs/${job.id}`} size="sm" variant="outline">
          Open job
        </ButtonLink>
      ),
    },
  ];

  if (loading) {
    return (
      <div className="space-y-4">
        <SkeletonCard rows={2} label="Loading project details..." />
        <SkeletonTable rows={4} label="Loading project jobs..." />
      </div>
    );
  }

  if (error || !project) {
    return (
      <ErrorState
        title="Unable to load project"
        message={error ?? "Project was not found."}
        onRetry={() => void loadProjectData()}
        actions={
          <ButtonLink href="/projects" size="sm" variant="outline">
            Back to projects
          </ButtonLink>
        }
      />
    );
  }

  const statusMeta = PROJECT_STATUS_META[project.status];
  const isArchived = project.status === "archived";

  return (
    <div className="space-y-5">
      <PageHeader
        title={project.name}
        description={project.description ?? "No production brief recorded for this project yet."}
        breadcrumbs={[
          { label: "Studio", href: "/dashboard" },
          { label: "Collections", href: "/projects" },
          { label: project.name },
        ]}
        meta={
          <>
            <Badge variant={statusMeta.variant} dot>
              {statusMeta.label}
            </Badge>
            {project.customer_reference && (
              <Badge variant="neutral" monospace>
                {project.customer_reference}
              </Badge>
            )}
          </>
        }
        actions={
          <>
            {canUpdateProject && (
              <>
                <Button
                  size="sm"
                  variant="outline"
                  leftIcon={<EditIcon className="h-3.5 w-3.5" />}
                  onClick={() => setEditOpen(true)}
                >
                  Edit
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  leftIcon={<ArchiveIcon className="h-3.5 w-3.5" />}
                  onClick={() => setArchiveOpen(true)}
                >
                  {isArchived ? "Restore" : "Archive"}
                </Button>
              </>
            )}
            {canDeleteProject && (
              <Button
                size="sm"
                variant="danger"
                leftIcon={<TrashIcon className="h-3.5 w-3.5" />}
                onClick={() => setDeleteOpen(true)}
              >
                Delete
              </Button>
            )}
            {canCreateJob && (
              <Button
                size="sm"
                variant="primary"
                disabled={isArchived}
                leftIcon={<PlusIcon className="h-3.5 w-3.5" />}
                onClick={() => setNewJobOpen(true)}
              >
                New job
              </Button>
            )}
          </>
        }
      />

      {isArchived && (
        <div
          role="status"
          className="rounded-lg border border-border bg-subtle px-4 py-3 text-sm text-ink-secondary"
        >
          This project is archived. Restore it to Active status before adding new jobs or moving
          jobs back into production.
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardContent compact>
            <p className="text-xs font-semibold uppercase tracking-wider text-muted">Jobs Total</p>
            <p className="mt-1 text-xl font-semibold tabular-nums text-ink">{project.job_count}</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent compact>
            <p className="text-xs font-semibold uppercase tracking-wider text-muted">
              Awaiting Review
            </p>
            <p className="mt-1 text-xl font-semibold tabular-nums text-ink">
              {project.needs_review_count}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent compact>
            <p className="text-xs font-semibold uppercase tracking-wider text-muted">Created By</p>
            <p className="mt-1 text-sm font-medium text-ink">
              {project.created_by?.full_name ?? "Workspace member"}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent compact>
            <p className="text-xs font-semibold uppercase tracking-wider text-muted">
              Last Updated
            </p>
            <time dateTime={project.updated_at} className="mt-1 block font-mono text-xs text-ink">
              {formatTimestamp(project.updated_at)}
            </time>
          </CardContent>
        </Card>
      </div>

      <Tabs
        label="Project workspace sections"
        items={[
          {
            id: "jobs",
            label: "Jobs",
            badge: <Badge variant="neutral">{project.jobs.length}</Badge>,
            content: (
              <Card>
                <CardHeader
                  title="Production Jobs"
                  description="Each job holds an active revision, status workflow, assignee, and linked artwork files."
                  actions={
                    canCreateJob && !isArchived ? (
                      <Button
                        size="sm"
                        variant="outline"
                        leftIcon={<PlusIcon className="h-3.5 w-3.5" />}
                        onClick={() => setNewJobOpen(true)}
                      >
                        Add job
                      </Button>
                    ) : undefined
                  }
                />
                <CardContent>
                  <DataTable
                    caption="Jobs in this project"
                    columns={jobColumns}
                    rows={project.jobs}
                    getRowKey={(job) => job.id}
                    emptyState={
                      <EmptyState
                        icon={<FileIcon className="h-4 w-4" />}
                        title="No jobs inside this project yet"
                        description={
                          isArchived
                            ? "Restore this project to Active status to create production jobs."
                            : canCreateJob
                              ? "Create the first production job inside this project to track workflow status and artwork assignment."
                              : "No jobs have been created inside this project yet."
                        }
                        action={
                          canCreateJob && !isArchived ? (
                            <Button
                              variant="primary"
                              leftIcon={<PlusIcon className="h-4 w-4" />}
                              onClick={() => setNewJobOpen(true)}
                            >
                              Create first job
                            </Button>
                          ) : undefined
                        }
                      />
                    }
                  />
                </CardContent>
              </Card>
            ),
          },
          {
            id: "activity",
            label: "Activity",
            badge: <Badge variant="neutral">{activity.length}</Badge>,
            content: (
              <Card>
                <CardHeader
                  title="Project & Job Activity"
                  description="Chronological audit trail covering this project and all jobs inside it."
                />
                <CardContent>
                  <ActivityTimeline events={activity} />
                </CardContent>
              </Card>
            ),
          },
        ]}
      />

      {orgId && (
        <>
          <ProjectFormDialog
            open={editOpen}
            onClose={() => setEditOpen(false)}
            organizationId={orgId}
            project={project}
            onSaved={() => {
              void loadProjectData();
            }}
          />

          <JobFormDialog
            open={newJobOpen}
            onClose={() => setNewJobOpen(false)}
            organizationId={orgId}
            projectId={project.id}
            onSaved={(created) => {
              router.push(`/jobs/${created.id}`);
            }}
          />
        </>
      )}

      <ConfirmDialog
        open={archiveOpen}
        onCancel={() => setArchiveOpen(false)}
        onConfirm={() => void handleArchiveToggle()}
        loading={mutating}
        tone="primary"
        title={isArchived ? "Restore project?" : "Archive project?"}
        description={
          isArchived
            ? `Restoring "${project.name}" sets its status back to Active.`
            : `Archiving "${project.name}" prevents new job creation until restored.`
        }
        confirmLabel={isArchived ? "Restore project" : "Archive project"}
      />

      <ConfirmDialog
        open={deleteOpen}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() => void handleDelete()}
        loading={mutating}
        tone="danger"
        title="Permanently delete project?"
        description={`Deleting "${project.name}" permanently deletes this project and its ${project.job_count} job(s).`}
        confirmLabel="Delete permanently"
      />
    </div>
  );
}

export default function ProjectDetailPage() {
  return (
    <ProtectedGate requiredPermission="project:view">
      <ProjectDetailContent />
    </ProtectedGate>
  );
}
