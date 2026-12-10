"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { EmptyState, ErrorState, SkeletonTable, TruncatedText } from "@/components/feedback/states";
import { PageHeader } from "@/components/layout/page-header";
import { ProtectedGate } from "@/components/protected-gate";
import { Badge } from "@/components/ui/badge";
import { Button, ButtonLink } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  ArchiveIcon,
  EditIcon,
  FolderIcon,
  PlusIcon,
  SearchIcon,
  TrashIcon,
} from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { Select, type SelectOption } from "@/components/ui/select";
import { DataTable, TablePagination, type TableColumn } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import { formatTimestamp, PROJECT_STATUS_META } from "@/features/projects/formatters";
import { ProjectFormDialog } from "@/features/projects/project-form-dialog";
import { ApiClientError, deleteProject, listProjects, updateProject } from "@/services/api-client";
import type {
  PaginatedProjects,
  ProjectSortOption,
  ProjectStatus,
  ProjectSummary,
} from "@/types/api";

const PAGE_SIZE = 10;

const STATUS_FILTER_OPTIONS: readonly SelectOption[] = [
  { value: "", label: "All statuses" },
  { value: "active", label: "Active" },
  { value: "archived", label: "Archived" },
];

const SORT_OPTIONS: readonly SelectOption[] = [
  { value: "updated_desc", label: "Recently updated" },
  { value: "updated_asc", label: "Oldest updated" },
  { value: "name_asc", label: "Name (A → Z)" },
  { value: "name_desc", label: "Name (Z → A)" },
  { value: "job_count_desc", label: "Most jobs" },
  { value: "created_desc", label: "Newest created" },
];

function ProjectsContent() {
  const toast = useToast();
  const { activeOrganization, workspaceRevision, hasPermission } = useAuth();
  const orgId = activeOrganization?.organization_id ?? null;

  const canCreate = hasPermission("project:create");
  const canUpdate = hasPermission("project:update");
  const canDelete = hasPermission("org:settings:manage");

  const [draftQuery, setDraftQuery] = useState("");
  const [draftStatus, setDraftStatus] = useState<ProjectStatus | "">("");
  const [draftSort, setDraftSort] = useState<ProjectSortOption>("updated_desc");

  const [appliedQuery, setAppliedQuery] = useState("");
  const [appliedStatus, setAppliedStatus] = useState<ProjectStatus | "">("");
  const [appliedSort, setAppliedSort] = useState<ProjectSortOption>("updated_desc");
  const [page, setPage] = useState(1);

  const [data, setData] = useState<PaginatedProjects | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingProject, setEditingProject] = useState<ProjectSummary | null>(null);
  const [archiveTarget, setArchiveTarget] = useState<ProjectSummary | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ProjectSummary | null>(null);
  const [mutating, setMutating] = useState(false);

  const fetchProjects = useCallback(async () => {
    if (!orgId) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const response = await listProjects(orgId, {
        q: appliedQuery,
        status: appliedStatus,
        sort: appliedSort,
        page,
        page_size: PAGE_SIZE,
      });
      setData(response);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load projects.");
    } finally {
      setLoading(false);
    }
  }, [appliedQuery, appliedSort, appliedStatus, orgId, page]);

  useEffect(() => {
    if (workspaceRevision < 0) {
      return;
    }
    void fetchProjects();
  }, [fetchProjects, workspaceRevision]);

  function handleFilterSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAppliedQuery(draftQuery);
    setAppliedStatus(draftStatus);
    setAppliedSort(draftSort);
    setPage(1);
  }

  function handleResetFilters() {
    setDraftQuery("");
    setDraftStatus("");
    setDraftSort("updated_desc");
    setAppliedQuery("");
    setAppliedStatus("");
    setAppliedSort("updated_desc");
    setPage(1);
  }

  async function handleConfirmArchiveToggle() {
    if (!orgId || !archiveTarget) {
      return;
    }
    const nextStatus: ProjectStatus = archiveTarget.status === "archived" ? "active" : "archived";
    setMutating(true);
    try {
      const updated = await updateProject(orgId, archiveTarget.id, { status: nextStatus });
      toast.success(
        nextStatus === "archived"
          ? `Archived "${updated.name}".`
          : `Restored "${updated.name}" to Active.`
      );
      setArchiveTarget(null);
      await fetchProjects();
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Failed to update project status.");
    } finally {
      setMutating(false);
    }
  }

  async function handleConfirmDelete() {
    if (!orgId || !deleteTarget) {
      return;
    }
    setMutating(true);
    try {
      await deleteProject(orgId, deleteTarget.id);
      toast.success(`Deleted project "${deleteTarget.name}".`);
      setDeleteTarget(null);
      await fetchProjects();
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Failed to delete project.");
    } finally {
      setMutating(false);
    }
  }

  const hasActiveFilters = Boolean(
    appliedQuery.trim() || appliedStatus || appliedSort !== "updated_desc"
  );

  const columns: TableColumn<ProjectSummary>[] = [
    {
      key: "name",
      header: "Collection",
      render: (project) => (
        <div className="min-w-0 max-w-md">
          <Link
            href={`/projects/${project.id}`}
            className="font-medium text-ink underline-offset-4 hover:text-accent-text hover:underline"
          >
            <TruncatedText text={project.name} />
          </Link>
          <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-muted">
            {project.customer_reference && (
              <span className="font-mono text-ink-secondary">{project.customer_reference}</span>
            )}
            {project.description && (
              <TruncatedText text={project.description} className="max-w-xs" />
            )}
          </div>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (project) => {
        const meta = PROJECT_STATUS_META[project.status];
        return (
          <Badge variant={meta.variant} dot>
            {meta.label}
          </Badge>
        );
      },
    },
    {
      key: "jobs",
      header: "Designs",
      render: (project) => (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="font-medium tabular-nums text-ink">{project.job_count}</span>
          {project.needs_review_count > 0 && (
            <Badge variant="warning">{project.needs_review_count} review</Badge>
          )}
        </div>
      ),
    },
    {
      key: "owner",
      header: "Created by",
      render: (project) => (
        <span className="text-xs text-ink-secondary">
          {project.created_by?.full_name ?? "Workspace"}
        </span>
      ),
    },
    {
      key: "updated",
      header: "Updated",
      render: (project) => (
        <time
          dateTime={project.updated_at}
          className="whitespace-nowrap font-mono text-xs text-muted"
        >
          {formatTimestamp(project.updated_at)}
        </time>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      align: "right",
      render: (project) => (
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          <ButtonLink href={`/projects/${project.id}`} size="sm" variant="outline">
            Open
          </ButtonLink>
          {canUpdate && (
            <>
              <Button
                size="sm"
                variant="ghost"
                aria-label={`Edit ${project.name}`}
                leftIcon={<EditIcon className="h-3.5 w-3.5" />}
                onClick={() => {
                  setEditingProject(project);
                  setDialogOpen(true);
                }}
              >
                Edit
              </Button>
              <Button
                size="sm"
                variant="ghost"
                aria-label={
                  project.status === "archived"
                    ? `Restore ${project.name}`
                    : `Archive ${project.name}`
                }
                leftIcon={<ArchiveIcon className="h-3.5 w-3.5" />}
                onClick={() => setArchiveTarget(project)}
              >
                {project.status === "archived" ? "Restore" : "Archive"}
              </Button>
            </>
          )}
          {canDelete && (
            <Button
              size="sm"
              variant="ghost"
              aria-label={`Delete ${project.name}`}
              className="text-status-dangerText hover:bg-status-dangerBg"
              leftIcon={<TrashIcon className="h-3.5 w-3.5" />}
              onClick={() => setDeleteTarget(project)}
            >
              Delete
            </Button>
          )}
        </div>
      ),
    },
  ];

  const items = data?.items ?? [];

  return (
    <div className="space-y-5">
      <PageHeader
        title="Collections"
        description="Optional folders for designs, by customer, season or range. Designs dropped in the Studio go to “My Designs”."
        breadcrumbs={[{ label: "Studio", href: "/dashboard" }, { label: "Collections" }]}
        meta={
          data && (
            <Badge variant="neutral" monospace>
              {data.total} total
            </Badge>
          )
        }
        actions={
          canCreate ? (
            <Button
              variant="primary"
              size="sm"
              leftIcon={<PlusIcon className="h-3.5 w-3.5" />}
              onClick={() => {
                setEditingProject(null);
                setDialogOpen(true);
              }}
            >
              New collection
            </Button>
          ) : undefined
        }
      />

      <Card>
        <CardContent compact>
          <div role="search">
            <form
              aria-label="Filter projects"
              onSubmit={handleFilterSubmit}
              className="grid gap-3 md:grid-cols-12 md:items-end"
            >
              <div className="md:col-span-5">
                <Input
                  name="q"
                  type="search"
                  label="Search collections"
                  placeholder="Search name, buyer code, or description..."
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={draftQuery}
                  onChange={(e) => setDraftQuery(e.target.value)}
                />
              </div>
              <div className="md:col-span-2">
                <Select
                  name="status"
                  label="Status"
                  options={STATUS_FILTER_OPTIONS}
                  value={draftStatus}
                  onChange={(e) => setDraftStatus(e.target.value as ProjectStatus | "")}
                />
              </div>
              <div className="md:col-span-3">
                <Select
                  name="sort"
                  label="Sort order"
                  options={SORT_OPTIONS}
                  value={draftSort}
                  onChange={(e) => setDraftSort(e.target.value as ProjectSortOption)}
                />
              </div>
              <div className="flex items-center gap-2 md:col-span-2 md:justify-end">
                <Button
                  type="submit"
                  variant="secondary"
                  leftIcon={<SearchIcon className="h-4 w-4" />}
                >
                  Apply
                </Button>
                {hasActiveFilters && (
                  <Button type="button" variant="ghost" onClick={handleResetFilters}>
                    Reset
                  </Button>
                )}
              </div>
            </form>
          </div>
        </CardContent>
      </Card>

      {loading && <SkeletonTable rows={5} label="Loading projects list..." />}

      {!loading && error && (
        <ErrorState
          title="Unable to load projects"
          message={error}
          onRetry={() => void fetchProjects()}
        />
      )}

      {!loading && !error && data && (
        <Card>
          <CardContent>
            <DataTable
              caption="Organization projects directory"
              columns={columns}
              rows={items}
              getRowKey={(project) => project.id}
              emptyState={
                hasActiveFilters ? (
                  <EmptyState
                    icon={<SearchIcon className="h-4 w-4" />}
                    title="No projects match these filters"
                    description="Try clearing your search query or switching back to all statuses."
                    action={
                      <Button variant="outline" onClick={handleResetFilters}>
                        Clear filters
                      </Button>
                    }
                  />
                ) : (
                  <EmptyState
                    icon={<FolderIcon className="h-4 w-4" />}
                    title="No projects in this workspace yet"
                    description={
                      canCreate
                        ? "Create your first textile artwork project to organize production jobs and track approval stages."
                        : "Ask a Designer, Prepress Operator, or Owner/Admin to create the first project."
                    }
                    action={
                      canCreate ? (
                        <Button
                          variant="primary"
                          leftIcon={<PlusIcon className="h-4 w-4" />}
                          onClick={() => {
                            setEditingProject(null);
                            setDialogOpen(true);
                          }}
                        >
                          Create first project
                        </Button>
                      ) : undefined
                    }
                  />
                )
              }
            />

            {data.total > 0 && (
              <TablePagination
                page={data.page}
                pageSize={data.page_size}
                totalItems={data.total}
                onPageChange={(nextPage) => setPage(nextPage)}
              />
            )}
          </CardContent>
        </Card>
      )}

      {orgId && (
        <ProjectFormDialog
          open={dialogOpen}
          onClose={() => {
            setDialogOpen(false);
            setEditingProject(null);
          }}
          organizationId={orgId}
          project={editingProject}
          onSaved={() => {
            void fetchProjects();
          }}
        />
      )}

      <ConfirmDialog
        open={archiveTarget !== null}
        onCancel={() => setArchiveTarget(null)}
        onConfirm={() => void handleConfirmArchiveToggle()}
        loading={mutating}
        tone="primary"
        title={archiveTarget?.status === "archived" ? "Restore project?" : "Archive project?"}
        description={
          archiveTarget?.status === "archived"
            ? `Restoring "${archiveTarget.name}" returns it to Active status and permits new job creation.`
            : `Archiving "${archiveTarget?.name ?? ""}" marks the project read-only for new job creation while preserving existing jobs and audit history.`
        }
        confirmLabel={archiveTarget?.status === "archived" ? "Restore project" : "Archive project"}
      />

      <ConfirmDialog
        open={deleteTarget !== null}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => void handleConfirmDelete()}
        loading={mutating}
        tone="danger"
        title="Permanently delete project?"
        description={`Deleting "${deleteTarget?.name ?? ""}" will permanently remove this project and its ${deleteTarget?.job_count ?? 0} associated job(s). This action cannot be undone.`}
        confirmLabel="Delete permanently"
      />
    </div>
  );
}

export default function ProjectsPage() {
  return (
    <ProtectedGate requiredPermission="project:view">
      <ProjectsContent />
    </ProtectedGate>
  );
}
