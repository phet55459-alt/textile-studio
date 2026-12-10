"use client";

import Link from "next/link";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { tip } from "@/components/ui/hint-layer";
import { FileIcon } from "@/components/ui/icons";
import { JOB_STATUS_META } from "@/features/projects/formatters";
import { getAssetPreviewUrl } from "@/services/api-client";
import type { JobSummary } from "@/types/api";

import { useAuthorizedImage } from "./use-authorized-image";

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) {
    return "";
  }
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) {
    return "";
  }
  const sec = Math.max(0, Math.round((Date.now() - then) / 1000));
  if (sec < 45) {
    return "just now";
  }
  const min = Math.round(sec / 60);
  if (min < 60) {
    return `${min} min ago`;
  }
  const hr = Math.round(min / 60);
  if (hr < 24) {
    return `${hr} h ago`;
  }
  const day = Math.round(hr / 24);
  if (day < 7) {
    return day === 1 ? "yesterday" : `${day} days ago`;
  }
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export interface DesignStatus {
  label: string;
  variant: BadgeVariant;
  hint: string;
}

const REVIEW_HINTS: Partial<Record<JobSummary["status"], string>> = {
  needs_review: "Sent for approval. Reviewers approve it in Pro tools.",
  approved: "Approved for production.",
  exported: "Marked as exported in the review workflow.",
  archived: "Archived. Open it to view or restore.",
};

/**
 * The badge a design card shows. A review status (in review, approved…) wins; otherwise the
 * card shows how far the design has got in the Studio, because nearly every Studio design
 * stays "draft" for its whole life and that label says nothing.
 */
export function designStatus(job: JobSummary): DesignStatus {
  const meta = JOB_STATUS_META[job.status];
  const review = REVIEW_HINTS[job.status];
  if (review) {
    return { label: meta.label, variant: meta.variant, hint: review };
  }
  switch (job.progress) {
    case "exported":
      return {
        label: "Exported",
        variant: "accent",
        hint: "Print files have been made. Open it to export again.",
      };
    case "screens_ready":
      return { label: "Screens ready", variant: "success", hint: "Next: export the print files." };
    case "colours_confirmed":
      return { label: "Inks chosen", variant: "info", hint: "Next: separate the screens." };
    case "new":
      return job.source_asset_id
        ? { label: "Artwork added", variant: "neutral", hint: "Next: check the inks." }
        : { label: "No artwork", variant: "neutral", hint: "Open it and upload the artwork." };
    default:
      return { label: meta.label, variant: meta.variant, hint: `Status: ${meta.label}.` };
  }
}

/** Thumbnail card for one design: artwork preview, name, status and last change. */
export function DesignCard({
  organizationId,
  job,
}: Readonly<{ organizationId: string; job: JobSummary }>) {
  const previewUrl = job.source_asset_id
    ? getAssetPreviewUrl(organizationId, job.id, job.source_asset_id)
    : null;
  const { src, loading } = useAuthorizedImage(previewUrl);
  const status = designStatus(job);

  return (
    <Link
      href={`/jobs/${job.id}`}
      className="ts-design-card group flex flex-col overflow-hidden rounded-xl border border-border bg-surface shadow-panel focus-visible:outline-offset-4"
    >
      <div className="ts-stage relative aspect-[4/3] w-full overflow-hidden">
        {src ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={src}
            alt=""
            className="absolute inset-0 h-full w-full object-contain p-3 transition-transform duration-300 group-hover:scale-[1.03]"
          />
        ) : loading ? (
          <div className="ts-shimmer absolute inset-0" />
        ) : (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 text-muted">
            <FileIcon className="h-6 w-6" />
            <span className="text-xs">No artwork yet</span>
          </div>
        )}
      </div>
      <div className="flex items-start justify-between gap-3 px-3.5 py-3">
        <div className="min-w-0">
          <p className="ts-truncate text-sm font-semibold text-ink">{job.name}</p>
          <p className="ts-truncate mt-0.5 text-xs text-muted">
            {job.project_name} · {formatRelativeTime(job.updated_at)}
          </p>
        </div>
        <Badge variant={status.variant} className="shrink-0" {...tip(status.hint)}>
          {status.label}
        </Badge>
      </div>
    </Link>
  );
}

export function DesignCardSkeleton() {
  return (
    <div className="overflow-hidden rounded-xl border border-border bg-surface">
      <div className="ts-shimmer aspect-[4/3] w-full" />
      <div className="space-y-2 px-3.5 py-3">
        <div className="ts-shimmer h-3.5 w-2/3 rounded" />
        <div className="ts-shimmer h-3 w-1/3 rounded" />
      </div>
    </div>
  );
}
