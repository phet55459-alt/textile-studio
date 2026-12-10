"use client";

import { useCallback, useEffect, useState } from "react";

import { ErrorState } from "@/components/feedback/states";
import { ProtectedGate } from "@/components/protected-gate";
import { Button, ButtonLink } from "@/components/ui/button";
import { tip } from "@/components/ui/hint-layer";
import { PlusIcon, SearchIcon } from "@/components/ui/icons";
import { useAuth } from "@/features/auth/auth-context";
import { DesignCard, DesignCardSkeleton } from "@/features/studio/design-card";
import { ApiClientError, listJobs } from "@/services/api-client";
import type { JobProgress, JobStatus, JobSummary } from "@/types/api";

interface DesignFilter {
  id: string;
  label: string;
  hint: string;
  status?: JobStatus;
  progress?: readonly JobProgress[];
}

// Studio designs stay "draft" until someone uses the review workflow, so the everyday
// filters follow how far a design has got; the review states keep their own chips.
const ALL_DESIGNS: DesignFilter = {
  id: "all",
  label: "All",
  hint: "Every design in this workspace.",
};

const FILTERS: readonly DesignFilter[] = [
  ALL_DESIGNS,
  {
    id: "in_progress",
    label: "In progress",
    hint: "Artwork or inks still being set up.",
    progress: ["new", "colours_confirmed"],
  },
  {
    id: "screens_ready",
    label: "Screens ready",
    hint: "Separated and ready to export.",
    progress: ["screens_ready"],
  },
  {
    id: "exported",
    label: "Exported",
    hint: "Print files have been made.",
    progress: ["exported"],
  },
  {
    id: "needs_review",
    label: "In review",
    hint: "Waiting for approval in Pro tools.",
    status: "needs_review",
  },
  {
    id: "approved",
    label: "Approved",
    hint: "Approved for production in Pro tools.",
    status: "approved",
  },
];

const PAGE_SIZE = 24;

function DesignsContent() {
  const { activeOrganization, workspaceRevision, hasPermission } = useAuth();
  const orgId = activeOrganization?.organization_id ?? null;
  const [query, setQuery] = useState("");
  const [filterId, setFilterId] = useState("all");
  const filter = FILTERS.find((f) => f.id === filterId) ?? ALL_DESIGNS;
  const [items, setItems] = useState<JobSummary[] | null>(null);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (nextPage: number, append: boolean) => {
      if (!orgId) {
        return;
      }
      setError(null);
      try {
        const res = await listJobs(orgId, {
          q: query,
          status: filter.status,
          progress: filter.progress,
          sort: "updated_desc",
          page: nextPage,
          page_size: PAGE_SIZE,
        });
        setItems((prev) => (append && prev ? [...prev, ...res.items] : res.items));
        setPage(res.page);
        setTotalPages(res.total_pages);
      } catch (err) {
        setError(err instanceof ApiClientError ? err.message : "Couldn't load designs.");
        if (!append) {
          // Unknown, not empty: never claim "No designs found" when the request failed.
          setItems(null);
        }
      }
    },
    [orgId, query, filter]
  );

  useEffect(() => {
    if (workspaceRevision < 0) {
      return;
    }
    const t = setTimeout(() => void load(1, false), query ? 250 : 0);
    return () => clearTimeout(t);
  }, [load, query, workspaceRevision]);

  return (
    <div className="mx-auto max-w-6xl space-y-6 pb-12 pt-2">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink">Designs</h1>
          <p className="mt-1 text-sm text-muted">Every artwork you have separated or started.</p>
        </div>
        {hasPermission("artwork:upload") && (
          <ButtonLink href="/dashboard" variant="primary">
            <PlusIcon className="h-4 w-4" />
            New design
          </ButtonLink>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <label className="relative min-w-[14rem] flex-1 sm:max-w-sm">
          <span className="sr-only">Search designs</span>
          <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search designs"
            className="min-h-[44px] w-full rounded-lg border border-border bg-surface pl-9 pr-3 text-sm text-ink placeholder:text-muted focus:border-accent-border"
          />
        </label>
        <div role="group" aria-label="Filter by status" className="flex flex-wrap gap-1.5">
          {FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={filterId === f.id}
              onClick={() => setFilterId(f.id)}
              {...tip(f.hint, { side: "bottom" })}
              className={
                filterId === f.id
                  ? "min-h-[36px] rounded-full bg-ink px-3.5 text-xs font-medium text-white"
                  : "min-h-[36px] rounded-full border border-border bg-surface px-3.5 text-xs font-medium text-ink-secondary hover:border-border-strong"
              }
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <ErrorState
          compact
          title="Couldn't load designs"
          message={error}
          onRetry={() => void (items?.length ? load(page + 1, true) : load(1, false))}
        />
      )}

      {error && !items?.length ? null : items === null ? (
        <div className="grid grid-cols-2 gap-4 md:grid-cols-3 lg:grid-cols-4">
          {Array.from({ length: 8 }, (_, i) => (
            <DesignCardSkeleton key={i} />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border px-6 py-16 text-center">
          <p className="text-sm font-medium text-ink">No designs found</p>
          <p className="mt-1 text-sm text-muted">
            {query || filterId !== "all"
              ? "Try a different search or filter."
              : "Drop your first artwork in the Studio."}
          </p>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-3 lg:grid-cols-4">
            {orgId &&
              items.map((job) => <DesignCard key={job.id} organizationId={orgId} job={job} />)}
          </div>
          {page < totalPages && (
            <div className="flex justify-center">
              <Button variant="outline" onClick={() => void load(page + 1, true)}>
                Load more
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default function DesignsPage() {
  return (
    <ProtectedGate requiredPermission="project:view">
      <DesignsContent />
    </ProtectedGate>
  );
}
