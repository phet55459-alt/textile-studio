"use client";

import { useEffect, useId, useRef, useState, type ChangeEvent, type DragEvent } from "react";

import { EmptyState, ErrorState, Skeleton, TruncatedFilename } from "@/components/feedback/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  DownloadIcon,
  FileIcon,
  RefreshIcon,
  ShieldIcon,
  TrashIcon,
  UploadIcon,
} from "@/components/ui/icons";
import { useToast } from "@/components/ui/toast";
import { formatByteSize, formatTimestamp } from "@/features/projects/formatters";
import { cn } from "@/lib/cn";
import {
  ApiClientError,
  fetchAuthorizedAssetBlobUrl,
  getAssetDownloadUrl,
  getAssetPreviewUrl,
  getUploadConfig,
  removeJobArtwork,
  retryAssetPreview,
  uploadArtworkWithProgress,
} from "@/services/api-client";
import type { ArtworkAssetItem, JobDetail, UploadConfig } from "@/types/api";

const ACCEPTED_MIME_HINT = ".png,.jpg,.jpeg,image/png,image/jpeg";

export interface ArtworkPanelProps {
  organizationId: string;
  job: JobDetail;
  canUpload: boolean;
  canView: boolean;
  onJobUpdated: (updatedJob: JobDetail, refreshActivity?: boolean) => void;
}

function formatDpi(dpiX: number | null, dpiY: number | null): string {
  if (!dpiX || !dpiY) {
    return "Not embedded";
  }
  if (Math.abs(dpiX - dpiY) < 0.1) {
    return `${Math.round(dpiX)} DPI`;
  }
  return `${dpiX} × ${dpiY} DPI`;
}

function formatEmbeddedMetadataSummary(meta: Record<string, unknown> | undefined): string {
  if (!meta || Object.keys(meta).length === 0) {
    return "None embedded";
  }
  const parts: string[] = [];
  if (meta["has_icc_profile"] === true) {
    const desc =
      typeof meta["icc_profile_description"] === "string" && meta["icc_profile_description"].trim()
        ? meta["icc_profile_description"].trim()
        : "Present";
    parts.push(`ICC (${desc})`);
  }
  const exif = meta["exif"];
  if (exif && typeof exif === "object" && !Array.isArray(exif)) {
    const exifObj = exif as Record<string, unknown>;
    if (exifObj["Orientation"] !== undefined) {
      parts.push(`EXIF Orientation ${String(exifObj["Orientation"])}`);
    }
    if (typeof exifObj["Software"] === "string" && exifObj["Software"].trim()) {
      parts.push(`Software: ${exifObj["Software"].trim()}`);
    }
    if (typeof exifObj["Model"] === "string" && exifObj["Model"].trim()) {
      parts.push(exifObj["Model"].trim());
    }
    const extraCount = Object.keys(exifObj).length;
    if (parts.length === 0 && extraCount > 0) {
      parts.push(`${extraCount} EXIF tag${extraCount === 1 ? "" : "s"}`);
    }
  }
  const containerText = meta["container_text"];
  if (containerText && typeof containerText === "object" && !Array.isArray(containerText)) {
    const keyCount = Object.keys(containerText).length;
    if (keyCount > 0) {
      parts.push(`${keyCount} PNG text tag${keyCount === 1 ? "" : "s"}`);
    }
  }
  if (typeof meta["gamma"] === "number") {
    parts.push(`Gamma ${meta["gamma"]}`);
  }
  if (meta["progressive"] === true) {
    parts.push("Progressive JPEG");
  }
  return parts.length > 0 ? parts.join(" · ") : "None embedded";
}

function getPreviewBadgeProps(status: ArtworkAssetItem["preview_status"]): {
  label: string;
  variant: "success" | "warning" | "danger" | "neutral";
} {
  switch (status) {
    case "ready":
      return { label: "Preview Ready", variant: "success" };
    case "pending":
      return { label: "Generating Preview", variant: "warning" };
    case "failed":
      return { label: "Preview Failed", variant: "danger" };
    default:
      return { label: "No Preview", variant: "neutral" };
  }
}

function safeRevokeObjectUrl(url: string | null) {
  if (url && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
    URL.revokeObjectURL(url);
  }
}

/**
 * Artwork upload dropzone, byte-progress bar, authenticated preview panel,
 * metadata inspector, replace/remove confirmation, and preserved source history.
 */
export function ArtworkPanel({
  organizationId,
  job,
  canUpload,
  canView,
  onJobUpdated,
}: ArtworkPanelProps) {
  const toast = useToast();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const uploadAbortRef = useRef<AbortController | null>(null);
  const dropzoneDescId = useId();
  const progressLabelId = useId();

  const [config, setConfig] = useState<UploadConfig | null>(null);
  const [dragActive, setDragActive] = useState(false);

  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadingFilename, setUploadingFilename] = useState<string | null>(null);
  const [lastAttemptFile, setLastAttemptFile] = useState<File | null>(null);
  const [uploadError, setUploadError] = useState<{
    message: string;
    code?: string | null;
  } | null>(null);

  const [pendingReplaceFile, setPendingReplaceFile] = useState<File | null>(null);
  const [removeTarget, setRemoveTarget] = useState<ArtworkAssetItem | null>(null);
  const [removing, setRemoving] = useState(false);
  const [retryingPreview, setRetryingPreview] = useState(false);

  const [previewObjectUrl, setPreviewObjectUrl] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewLoadError, setPreviewLoadError] = useState<string | null>(null);
  const [previewRefreshNonce, setPreviewRefreshNonce] = useState(0);

  const sourceAsset = job.source_asset ?? null;
  const isLocked =
    job.project_status === "archived" ||
    job.status === "approved" ||
    job.status === "exported" ||
    job.status === "archived";

  useEffect(() => {
    let active = true;
    void getUploadConfig()
      .then((cfg) => {
        if (active) {
          setConfig(cfg);
        }
      })
      .catch(() => {
        // Fallback defaults remain enforced server-side even if config fetch fails.
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const activeAssetId = sourceAsset?.id ?? null;
    const previewReady = sourceAsset?.preview_status === "ready";
    if (!canView || !activeAssetId || !previewReady) {
      setPreviewObjectUrl((prev) => {
        safeRevokeObjectUrl(prev);
        return null;
      });
      setPreviewLoading(false);
      setPreviewLoadError(null);
      return;
    }

    const controller = new AbortController();
    let createdUrl: string | null = null;
    setPreviewLoading(true);
    setPreviewLoadError(null);

    const streamUrl = getAssetPreviewUrl(organizationId, job.id, activeAssetId);
    void fetchAuthorizedAssetBlobUrl(streamUrl, controller.signal)
      .then((blobUrl) => {
        createdUrl = blobUrl;
        setPreviewObjectUrl((prev) => {
          safeRevokeObjectUrl(prev);
          return blobUrl;
        });
      })
      .catch((err) => {
        if (controller.signal.aborted) {
          return;
        }
        setPreviewLoadError(
          err instanceof ApiClientError ? err.message : "Unable to load artwork preview."
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setPreviewLoading(false);
        }
      });

    return () => {
      controller.abort();
      safeRevokeObjectUrl(createdUrl);
    };
  }, [
    canView,
    job.id,
    organizationId,
    previewRefreshNonce,
    sourceAsset?.id,
    sourceAsset?.preview_asset_id,
    sourceAsset?.preview_status,
  ]);

  function validateClientQuickChecks(file: File): string | null {
    const ext = file.name.includes(".")
      ? `.${file.name.split(".").pop()?.toLowerCase() ?? ""}`
      : "";
    const allowedExts = config?.allowed_extensions ?? [".png", ".jpg", ".jpeg"];
    if (!allowedExts.includes(ext)) {
      return `Unsupported file extension "${ext || "unknown"}". Select a PNG or JPEG/JPG image.`;
    }
    if (file.size <= 0) {
      return "Selected file is empty (0 bytes).";
    }
    const maxBytes = config?.max_upload_size_bytes ?? 50 * 1024 * 1024;
    if (file.size > maxBytes) {
      return `File exceeds configured limit (${config?.max_upload_size_mb ?? 50} MB).`;
    }
    return null;
  }

  async function executeUpload(file: File, replace: boolean) {
    const quickError = validateClientQuickChecks(file);
    if (quickError) {
      setLastAttemptFile(file);
      setUploadError({ message: quickError, code: "CLIENT_VALIDATION_FAILED" });
      return;
    }

    uploadAbortRef.current?.abort();
    const controller = new AbortController();
    uploadAbortRef.current = controller;

    setUploading(true);
    setUploadProgress(0);
    setUploadingFilename(file.name);
    setLastAttemptFile(file);
    setUploadError(null);

    try {
      const updatedJob = await uploadArtworkWithProgress({
        organizationId,
        jobId: job.id,
        file,
        replace,
        onProgress: (pct) => setUploadProgress(pct),
        signal: controller.signal,
      });
      setLastAttemptFile(null);
      setUploadProgress(100);
      toast.success(
        replace
          ? `Replaced source artwork with "${updatedJob.source_asset?.original_filename ?? file.name}".`
          : `Uploaded "${updatedJob.source_asset?.original_filename ?? file.name}".`
      );
      onJobUpdated(updatedJob, true);
    } catch (err) {
      if (err instanceof ApiClientError && err.code === "UPLOAD_CANCELLED") {
        toast.info("Artwork upload cancelled.");
        setUploadError(null);
      } else {
        const message =
          err instanceof ApiClientError ? err.message : "Artwork upload failed. Please retry.";
        const code = err instanceof ApiClientError ? err.code : null;
        setUploadError({ message, code });
        toast.error(message);
      }
    } finally {
      uploadAbortRef.current = null;
      setUploading(false);
      setUploadProgress(null);
      setUploadingFilename(null);
    }
  }

  function handleSelectedFile(file: File | null | undefined) {
    if (!file || uploading) {
      return;
    }
    if (sourceAsset) {
      const quickError = validateClientQuickChecks(file);
      if (quickError) {
        setLastAttemptFile(file);
        setUploadError({ message: quickError, code: "CLIENT_VALIDATION_FAILED" });
        return;
      }
      setPendingReplaceFile(file);
      return;
    }
    void executeUpload(file, false);
  }

  function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    handleSelectedFile(file);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragActive(false);
    if (!canUpload || isLocked || uploading) {
      return;
    }
    const file = event.dataTransfer.files?.[0];
    handleSelectedFile(file);
  }

  async function handleRetryPreviewGeneration() {
    if (!sourceAsset || retryingPreview) {
      return;
    }
    setRetryingPreview(true);
    try {
      const updated = await retryAssetPreview(organizationId, job.id, sourceAsset.id);
      onJobUpdated(updated, true);
      if (updated.source_asset?.preview_status === "ready") {
        toast.success("Preview thumbnail regenerated.");
        setPreviewRefreshNonce((n) => n + 1);
      } else {
        toast.warning("Preview generation still failed. Original artwork remains safe.");
      }
    } catch (err) {
      toast.error(
        err instanceof ApiClientError ? err.message : "Unable to regenerate preview thumbnail."
      );
    } finally {
      setRetryingPreview(false);
    }
  }

  async function handleConfirmRemove() {
    if (!removeTarget || removing) {
      return;
    }
    setRemoving(true);
    try {
      const updated = await removeJobArtwork(organizationId, job.id, removeTarget.id);
      toast.success(
        `Detached "${removeTarget.original_filename}" from active job (original preserved).`
      );
      setRemoveTarget(null);
      onJobUpdated(updated, true);
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to remove artwork.");
    } finally {
      setRemoving(false);
    }
  }

  const maxSizeMb = config?.max_upload_size_mb ?? 50;
  const maxPixelsLabel = (config?.max_image_pixels ?? 100_000_000).toLocaleString();
  const maxDimLabel = (config?.max_image_dimension_px ?? 20_000).toLocaleString();

  return (
    <Card>
      <CardHeader
        title="Source Artwork & Preview"
        description="Private original artwork is verified server-side, stored immutably with SHA-256 verification, and previewed separately."
        actions={
          <div className="flex flex-wrap items-center gap-1.5">
            {sourceAsset && (
              <Badge variant="neutral" icon={<ShieldIcon className="h-3 w-3" />}>
                Original Preserved
              </Badge>
            )}
            <Badge variant="neutral">{job.asset_count} active</Badge>
          </div>
        }
      />

      <CardContent className="space-y-5">
        {canUpload && !isLocked && (
          <input
            ref={fileInputRef}
            type="file"
            accept={ACCEPTED_MIME_HINT}
            aria-label="Choose artwork image file"
            className="visually-hidden"
            onChange={handleFileInputChange}
          />
        )}

        {uploading && (
          <div
            role="status"
            aria-live="polite"
            className="space-y-2 rounded-lg border border-accent-border bg-accent-soft p-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span id={progressLabelId} className="font-medium text-ink">
                Uploading {uploadingFilename ?? "artwork"}…{" "}
                {uploadProgress !== null ? `${uploadProgress}%` : "Inspecting…"}
              </span>
              <Button size="sm" variant="outline" onClick={() => uploadAbortRef.current?.abort()}>
                Cancel upload
              </Button>
            </div>
            <progress
              className="ts-progress"
              aria-labelledby={progressLabelId}
              max={100}
              value={uploadProgress !== null && uploadProgress < 100 ? uploadProgress : undefined}
            />
          </div>
        )}

        {uploadError && !uploading && (
          <ErrorState
            title="Artwork upload rejected"
            message={uploadError.message}
            code={uploadError.code}
            onRetry={
              lastAttemptFile
                ? () => {
                    if (sourceAsset) {
                      setPendingReplaceFile(lastAttemptFile);
                    } else {
                      void executeUpload(lastAttemptFile, false);
                    }
                  }
                : undefined
            }
            retryLabel="Retry upload"
            actions={
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setUploadError(null);
                  setLastAttemptFile(null);
                }}
              >
                Dismiss
              </Button>
            }
          />
        )}

        {!sourceAsset && !uploading && (
          <>
            {canUpload && !isLocked ? (
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragActive(true);
                }}
                onDragLeave={() => setDragActive(false)}
                onDrop={handleDrop}
                aria-describedby={dropzoneDescId}
                className={cn(
                  "flex flex-col items-center justify-center gap-3 rounded-lg border-2 border-dashed p-6 text-center transition-colors",
                  dragActive
                    ? "border-accent bg-accent-soft"
                    : "border-border bg-subtle/40 hover:border-accent-text hover:bg-subtle/70"
                )}
              >
                <span className="inline-flex h-10 w-10 items-center justify-center rounded-full border border-border bg-surface text-accent-text">
                  <UploadIcon className="h-5 w-5" />
                </span>
                <div>
                  <p className="text-sm font-semibold text-ink">
                    Drop PNG or JPEG/JPG artwork here, or choose a file
                  </p>
                  <p id={dropzoneDescId} className="mt-1 text-xs text-muted">
                    Allowed formats: PNG, JPEG/JPG · Provisional limits: up to {maxSizeMb} MB,{" "}
                    {maxPixelsLabel} px total, max {maxDimLabel} px per side
                  </p>
                </div>
                <Button
                  variant="primary"
                  size="sm"
                  leftIcon={<UploadIcon className="h-3.5 w-3.5" />}
                  onClick={() => fileInputRef.current?.click()}
                >
                  Select artwork file
                </Button>
              </div>
            ) : (
              <EmptyState
                icon={<FileIcon className="h-4 w-4" />}
                title="No source artwork attached"
                description={
                  isLocked
                    ? "This job or parent project is locked/archived and cannot accept new artwork uploads."
                    : "Your workspace role has read-only artwork viewing access."
                }
              />
            )}
          </>
        )}

        {sourceAsset && (
          <div
            onDragOver={(e) => {
              if (!canUpload || isLocked || uploading) {
                return;
              }
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
            className={cn(
              "grid gap-5 rounded-lg transition-colors md:grid-cols-12",
              dragActive && canUpload && !isLocked
                ? "ring-2 ring-accent ring-offset-2 bg-accent-soft/40 p-1"
                : ""
            )}
          >
            <div className="space-y-3 md:col-span-5">
              <div className="ts-checkerboard flex min-h-[220px] items-center justify-center overflow-hidden rounded-lg border border-border p-3">
                {sourceAsset.preview_status === "ready" && previewLoading && (
                  <div className="w-full space-y-2 p-4">
                    <Skeleton className="h-36 w-full" />
                    <Skeleton className="mx-auto h-3 w-28" />
                  </div>
                )}

                {sourceAsset.preview_status === "ready" && !previewLoading && previewObjectUrl && (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={previewObjectUrl}
                    alt={`Derived preview of ${sourceAsset.original_filename}`}
                    className="max-h-64 w-auto max-w-full rounded object-contain"
                  />
                )}

                {sourceAsset.preview_status === "ready" && !previewLoading && previewLoadError && (
                  <ErrorState
                    compact
                    title="Preview stream unavailable"
                    message={previewLoadError}
                    onRetry={() => setPreviewRefreshNonce((n) => n + 1)}
                  />
                )}

                {sourceAsset.preview_status === "failed" && (
                  <ErrorState
                    compact
                    title="Preview generation failed"
                    message={
                      sourceAsset.preview_error ??
                      "Preview thumbnail could not be generated. The original source remains intact."
                    }
                    actions={
                      canUpload ? (
                        <Button
                          size="sm"
                          variant="outline"
                          loading={retryingPreview}
                          leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
                          onClick={() => void handleRetryPreviewGeneration()}
                        >
                          Retry preview
                        </Button>
                      ) : undefined
                    }
                  />
                )}

                {sourceAsset.preview_status !== "ready" &&
                  sourceAsset.preview_status !== "failed" && (
                    <div className="rounded bg-white/90 px-3 py-1.5 text-center text-xs font-medium text-slate-700 shadow-sm">
                      Preview thumbnail not yet generated.
                    </div>
                  )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                <span>Derived PNG preview · Original unaltered</span>
                {canUpload && sourceAsset.preview_status !== "ready" && (
                  <Button
                    size="sm"
                    variant="ghost"
                    loading={retryingPreview}
                    leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
                    onClick={() => void handleRetryPreviewGeneration()}
                  >
                    Generate preview
                  </Button>
                )}
              </div>
            </div>

            <div className="flex flex-col justify-between gap-4 md:col-span-7">
              <div className="space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <TruncatedFilename
                      filename={sourceAsset.original_filename}
                      className="text-sm font-semibold text-ink"
                    />
                    <p className="mt-0.5 text-xs text-muted">
                      Uploaded{" "}
                      <time dateTime={sourceAsset.created_at}>
                        {formatTimestamp(sourceAsset.created_at)}
                      </time>
                    </p>
                  </div>
                  {(() => {
                    const pBadge = getPreviewBadgeProps(sourceAsset.preview_status);
                    return (
                      <Badge variant={pBadge.variant} dot>
                        {pBadge.label}
                      </Badge>
                    );
                  })()}
                </div>

                <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 rounded-md border border-border-subtle bg-subtle p-3 text-xs sm:grid-cols-3">
                  <div>
                    <dt className="font-semibold uppercase tracking-wider text-muted">Format</dt>
                    <dd className="mt-0.5 font-mono text-ink">{sourceAsset.mime_type}</dd>
                  </div>
                  <div>
                    <dt className="font-semibold uppercase tracking-wider text-muted">File Size</dt>
                    <dd className="mt-0.5 font-mono text-ink">
                      {formatByteSize(sourceAsset.file_size_bytes)}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-semibold uppercase tracking-wider text-muted">
                      Dimensions
                    </dt>
                    <dd className="mt-0.5 font-mono text-ink">
                      {sourceAsset.width && sourceAsset.height
                        ? `${sourceAsset.width} × ${sourceAsset.height} px`
                        : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-semibold uppercase tracking-wider text-muted">
                      Total Pixels
                    </dt>
                    <dd className="mt-0.5 font-mono text-ink">
                      {sourceAsset.pixel_count ? sourceAsset.pixel_count.toLocaleString() : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-semibold uppercase tracking-wider text-muted">
                      Colour Mode
                    </dt>
                    <dd className="mt-0.5 font-mono text-ink">
                      {sourceAsset.colour_mode ?? "—"}
                      {sourceAsset.has_alpha ? " · Alpha" : " · Opaque"}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-semibold uppercase tracking-wider text-muted">
                      Embedded DPI
                    </dt>
                    <dd className="mt-0.5 font-mono text-ink">
                      {formatDpi(sourceAsset.embedded_dpi_x, sourceAsset.embedded_dpi_y)}
                    </dd>
                  </div>
                  <div className="col-span-2 sm:col-span-3">
                    <dt className="font-semibold uppercase tracking-wider text-muted">
                      EXIF & Embedded Tags
                    </dt>
                    <dd className="mt-0.5 text-ink">
                      {formatEmbeddedMetadataSummary(sourceAsset.embedded_metadata)}
                    </dd>
                  </div>
                  <div className="col-span-2 sm:col-span-3">
                    <dt className="font-semibold uppercase tracking-wider text-muted">
                      SHA-256 Checksum
                    </dt>
                    <dd
                      title={sourceAsset.checksum_sha256}
                      className="mt-0.5 truncate font-mono text-[11px] text-ink-secondary"
                    >
                      {sourceAsset.checksum_sha256}
                    </dd>
                  </div>
                </dl>
              </div>

              <div className="flex flex-wrap items-center gap-2 border-t border-border-subtle pt-3">
                {canView && (
                  <a
                    href={getAssetDownloadUrl(organizationId, job.id, sourceAsset.id)}
                    download={sourceAsset.original_filename}
                    className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-md border border-border bg-surface px-3 py-1.5 text-xs font-medium text-ink transition-colors hover:bg-subtle"
                  >
                    <DownloadIcon className="h-3.5 w-3.5" />
                    <span>Download original</span>
                  </a>
                )}

                {canUpload && !isLocked && (
                  <>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={uploading}
                      leftIcon={<UploadIcon className="h-3.5 w-3.5" />}
                      onClick={() => fileInputRef.current?.click()}
                    >
                      Replace artwork
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      disabled={uploading}
                      leftIcon={<TrashIcon className="h-3.5 w-3.5" />}
                      onClick={() => setRemoveTarget(sourceAsset)}
                    >
                      Remove from job
                    </Button>
                  </>
                )}
              </div>
            </div>
          </div>
        )}

        {job.preserved_source_assets.length > 0 && (
          <div className="border-t border-border-subtle pt-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted">
              Preserved Previous Source Originals ({job.preserved_source_assets.length})
            </h3>
            <ul className="mt-2 divide-y divide-border-subtle rounded-md border border-border-subtle bg-subtle px-3">
              {job.preserved_source_assets.map((prevAsset) => (
                <li
                  key={prevAsset.id}
                  className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <TruncatedFilename
                      filename={prevAsset.original_filename}
                      className="font-medium text-ink"
                    />
                    <p className="font-mono text-[11px] text-muted">
                      {prevAsset.width && prevAsset.height
                        ? `${prevAsset.width}×${prevAsset.height} · `
                        : ""}
                      {formatByteSize(prevAsset.file_size_bytes)} ·{" "}
                      {prevAsset.checksum_sha256.slice(0, 12)}…
                    </p>
                  </div>
                  {canView && (
                    <a
                      href={getAssetDownloadUrl(organizationId, job.id, prevAsset.id)}
                      download={prevAsset.original_filename}
                      className="font-medium text-accent-text underline-offset-4 hover:underline"
                    >
                      Download
                    </a>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </CardContent>

      <ConfirmDialog
        open={pendingReplaceFile !== null}
        onCancel={() => setPendingReplaceFile(null)}
        onConfirm={() => {
          const nextFile = pendingReplaceFile;
          setPendingReplaceFile(null);
          if (nextFile) {
            void executeUpload(nextFile, true);
          }
        }}
        tone="primary"
        title="Replace active source artwork?"
        description={`Uploading "${pendingReplaceFile?.name ?? ""}" will set it as this job's active source artwork. The previous original "${sourceAsset?.original_filename ?? ""}" remains preserved in job source history.`}
        confirmLabel="Replace artwork"
      />

      <ConfirmDialog
        open={removeTarget !== null}
        onCancel={() => setRemoveTarget(null)}
        onConfirm={() => void handleConfirmRemove()}
        loading={removing}
        tone="danger"
        title="Remove artwork from active job?"
        description={`Detaches "${removeTarget?.original_filename ?? ""}" from active job processing so you can upload another file. The original source file remains preserved in job history.`}
        confirmLabel="Remove artwork"
      />
    </Card>
  );
}
