"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { ErrorState } from "@/components/feedback/states";
import { ProtectedGate } from "@/components/protected-gate";
import { ArrowRightIcon } from "@/components/ui/icons";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import { ArtworkDropZone } from "@/features/studio/artwork-drop-zone";
import { DesignCard, DesignCardSkeleton } from "@/features/studio/design-card";
import { createDesignFromFile, type QuickCreateStage } from "@/features/studio/quick-create";
import { ApiClientError, listJobs } from "@/services/api-client";
import type { JobSummary } from "@/types/api";

const STAGE_LABEL: Record<QuickCreateStage, string> = {
  preparing: "Creating your design…",
  uploading: "Uploading artwork…",
  analysing: "Finding the inks…",
};

function greeting(): string {
  const h = new Date().getHours();
  if (h < 12) {
    return "Good morning";
  }
  if (h < 18) {
    return "Good afternoon";
  }
  return "Good evening";
}

function StudioHome() {
  const router = useRouter();
  const toast = useToast();
  const { me, activeOrganization, workspaceRevision, hasPermission } = useAuth();
  const orgId = activeOrganization?.organization_id ?? null;
  const canCreate = hasPermission("project:create") && hasPermission("artwork:upload");

  const [recent, setRecent] = useState<JobSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [recentError, setRecentError] = useState<string | null>(null);
  const [stage, setStage] = useState<QuickCreateStage | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [fileName, setFileName] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadRecent = useCallback(async () => {
    if (!orgId) {
      return;
    }
    setRecentError(null);
    try {
      const page = await listJobs(orgId, { sort: "updated_desc", page_size: 8 });
      setRecent(page.items.filter((j) => j.status !== "archived"));
      setTotal(page.total);
    } catch (err) {
      // Never show "no designs yet" when the list simply failed to load.
      setRecent(null);
      setRecentError(
        err instanceof ApiClientError ? err.message : "Couldn't load your recent designs."
      );
    }
  }, [orgId]);

  useEffect(() => {
    if (workspaceRevision < 0) {
      return;
    }
    void loadRecent();
  }, [loadRecent, workspaceRevision]);

  useEffect(() => () => abortRef.current?.abort(), []);

  async function handleFile(file: File) {
    if (!orgId) {
      return;
    }
    const controller = new AbortController();
    abortRef.current = controller;
    setFileName(file.name);
    setProgress(null);
    try {
      const jobId = await createDesignFromFile({
        organizationId: orgId,
        file,
        onStage: setStage,
        onProgress: setProgress,
        signal: controller.signal,
      });
      router.push(`/jobs/${jobId}`);
    } catch (err) {
      setStage(null);
      setFileName(null);
      if (err instanceof ApiClientError && err.code === "UPLOAD_CANCELLED") {
        return;
      }
      toast.error(err instanceof ApiClientError ? err.message : "Couldn't start that design.");
    }
  }

  const firstName = me?.user.full_name?.split(" ")[0] ?? "";

  return (
    <div className="mx-auto max-w-5xl space-y-12 pb-12 pt-4 sm:pt-8">
      <section className="ts-fade-up space-y-6">
        <div className="space-y-3 text-center">
          <p className="text-sm font-medium text-muted">
            {greeting()}
            {firstName ? `, ${firstName}` : ""}
          </p>
          <h1 className="text-balance text-3xl font-semibold tracking-tight text-ink sm:text-[2.6rem] sm:leading-[1.1]">
            Artwork in. Print-ready screens out.
          </h1>
          <p className="mx-auto max-w-xl text-pretty text-base text-muted">
            Drop a design and Textile Studio finds the inks, separates every screen and prepares
            Photoshop and engraving files at 300 dpi.
          </p>
        </div>

        {canCreate ? (
          <ArtworkDropZone
            onFile={(f) => void handleFile(f)}
            disabled={stage !== null}
            busyContent={
              stage ? (
                <div className="flex w-full max-w-sm flex-col items-center gap-4" aria-live="polite">
                  <span
                    aria-hidden="true"
                    className="h-10 w-10 animate-spin rounded-full border-[3px] border-accent-soft border-t-accent"
                  />
                  <div className="space-y-1">
                    <p className="text-lg font-semibold text-ink">{STAGE_LABEL[stage]}</p>
                    {fileName && <p className="ts-truncate text-sm text-muted">{fileName}</p>}
                  </div>
                  {stage === "uploading" && (
                    <progress
                      className="ts-progress"
                      max={100}
                      value={progress ?? undefined}
                      aria-label="Upload progress"
                    />
                  )}
                </div>
              ) : undefined
            }
          />
        ) : (
          <p className="rounded-xl border border-border bg-surface p-6 text-center text-sm text-muted">
            Your role can view designs but not add new ones.
          </p>
        )}

        <ol className="mx-auto grid max-w-3xl grid-cols-1 gap-3 text-sm sm:grid-cols-3">
          {[
            ["1", "Drop artwork", "PNG or JPEG, any size"],
            ["2", "Check the colours", "Inks are detected for you"],
            ["3", "Download", "PSD with spot channels, 1-bit TIFFs"],
          ].map(([n, title, sub]) => (
            <li key={n} className="flex items-center gap-3 rounded-xl px-3 py-2">
              <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-border bg-surface text-xs font-semibold text-ink-secondary">
                {n}
              </span>
              <span className="min-w-0">
                <span className="block font-medium text-ink">{title}</span>
                <span className="block text-xs text-muted">{sub}</span>
              </span>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="recent-heading" className="space-y-4">
        <div className="flex items-end justify-between gap-3">
          <h2 id="recent-heading" className="text-lg font-semibold tracking-tight text-ink">
            Recent designs
          </h2>
          {total > 0 && (
            <Link
              href="/designs"
              className="inline-flex min-h-[44px] items-center gap-1.5 text-sm font-medium text-accent-text hover:underline"
            >
              View all {total}
              <ArrowRightIcon className="h-3.5 w-3.5" />
            </Link>
          )}
        </div>
        {recentError ? (
          <ErrorState
            compact
            title="Couldn't load your designs"
            message={recentError}
            onRetry={() => void loadRecent()}
          />
        ) : recent === null ? (
          <div className="grid grid-cols-2 gap-4 md:grid-cols-3 lg:grid-cols-4">
            {Array.from({ length: 4 }, (_, i) => (
              <DesignCardSkeleton key={i} />
            ))}
          </div>
        ) : recent.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border px-6 py-10 text-center text-sm text-muted">
            Your designs will appear here.
          </p>
        ) : (
          <div className="grid grid-cols-2 gap-4 md:grid-cols-3 lg:grid-cols-4">
            {orgId &&
              recent.map((job) => <DesignCard key={job.id} organizationId={orgId} job={job} />)}
          </div>
        )}
      </section>
    </div>
  );
}

export default function DashboardPage() {
  return (
    <ProtectedGate requiredPermission="project:view">
      <StudioHome />
    </ProtectedGate>
  );
}
