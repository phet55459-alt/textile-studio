"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

import { EmptyState, ErrorState, SkeletonCard } from "@/components/feedback/states";
import { StatusMark } from "@/components/react-bits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import {
  AlertCircleIcon,
  AlertTriangleIcon,
  CheckCircleIcon,
  DownloadIcon,
  FileIcon,
  RefreshIcon,
  ShieldIcon,
} from "@/components/ui/icons";
import { Checkbox, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";
import { formatByteSize, formatTimestamp } from "@/features/projects/formatters";
import {
  ApiClientError,
  classifyPollingError,
  createExportDownloadLink,
  createRevisionExport,
  getExportSizePreview,
  getJobExportState,
  resolveApiUrl,
  retryExport,
  runRevisionPreflight,
} from "@/services/api-client";
import type {
  ExportDownloadLinkItem,
  ExportFormat,
  ExportRecordItem,
  ExportSizePreview,
  JobDetail,
  JobExportState,
  PreflightReportItem,
} from "@/types/api";

export interface ExportPanelProps {
  organizationId: string;
  job: JobDetail;
  canRunPreflight: boolean;
  canCreateExport: boolean;
  canDownloadExport: boolean;
  canView: boolean;
  hasUnsavedEditorChanges?: boolean;
  syncVersion?: number;
  onActivityRefresh?: () => void;
}

function makeExportIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `exp-${crypto.randomUUID()}`;
  }
  return `exp-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function getExportStatusBadge(status: ExportRecordItem["status"]): {
  label: string;
  variant: "neutral" | "info" | "success" | "danger" | "warning";
} {
  switch (status) {
    case "queued":
      return { label: "Queued", variant: "neutral" };
    case "running":
      return { label: "Running", variant: "info" };
    case "succeeded":
      return { label: "Completed", variant: "success" };
    case "failed":
      return { label: "Failed", variant: "danger" };
    case "cancelled":
      return { label: "Cancelled", variant: "warning" };
  }
}

function getPreflightBadge(report: PreflightReportItem): {
  label: string;
  variant: "success" | "warning" | "danger";
} {
  if (report.has_blocking_errors || report.overall_status === "error") {
    return { label: `Blocked (${report.error_count} error)`, variant: "danger" };
  }
  if (report.overall_status === "warning" || report.warning_count > 0) {
    return { label: `Passed with ${report.warning_count} warning(s)`, variant: "warning" };
  }
  return { label: "Preflight Passed", variant: "success" };
}

/**
 * Phase 10/11 Structural Preflight Gate & Production Deliverables Export Workspace (`SRS FR-PF / FR-EXP`).
 */
export function ExportPanel({
  organizationId,
  job,
  canRunPreflight,
  canCreateExport,
  canDownloadExport,
  canView,
  hasUnsavedEditorChanges = false,
  syncVersion = 0,
  onActivityRefresh,
}: ExportPanelProps) {
  const toast = useToast();
  const toastRef = useRef(toast);
  toastRef.current = toast;
  const onActivityRefreshRef = useRef(onActivityRefresh);
  onActivityRefreshRef.current = onActivityRefresh;

  const revisionSelectId = useId();
  const formatSelectId = useId();

  const [exportState, setExportState] = useState<JobExportState | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [selectedRevisionId, setSelectedRevisionId] = useState<string>("");
  const [exportFormat, setExportFormat] = useState<ExportFormat>("zip_bundle");
  const [includePngPlates, setIncludePngPlates] = useState(true);
  const [includeComposite, setIncludeComposite] = useState(true);
  const [includePsdLayered, setIncludePsdLayered] = useState(false);
  const [psdIncludeBackground, setPsdIncludeBackground] = useState(false);
  const [includePsdMultichannel, setIncludePsdMultichannel] = useState(false);
  const [psdSpotSolidity, setPsdSpotSolidity] = useState(85);
  const [psdSpotChannelMode, setPsdSpotChannelMode] = useState<"multichannel" | "rgb_plus_spot">(
    "multichannel"
  );
  const [includeTiffScreens, setIncludeTiffScreens] = useState(false);
  const [tiffCompression, setTiffCompression] = useState<"group4" | "lzw" | "none">("group4");
  const [tiffPolarity, setTiffPolarity] = useState<"ink_black" | "ink_white">("ink_black");
  const [trapPx, setTrapPx] = useState(0);
  // Production resolution: every deliverable is rendered at this dpi ("native" = no resampling).
  const [outputDpi, setOutputDpi] = useState<string>("300");
  const [sourceDpi, setSourceDpi] = useState<string>("auto");
  const [includeJsonManifest, setIncludeJsonManifest] = useState(true);
  const [includeCsvManifest, setIncludeCsvManifest] = useState(true);
  const [includeZipBundle, setIncludeZipBundle] = useState(true);
  const [warningAcknowledged, setWarningAcknowledged] = useState(false);
  const [checkRepeatSeams, setCheckRepeatSeams] = useState(false);
  const [screenCircumferenceMm, setScreenCircumferenceMm] = useState<string>("");

  const [runningPreflight, setRunningPreflight] = useState(false);
  const [creatingExport, setCreatingExport] = useState(false);
  const [retryingExportId, setRetryingExportId] = useState<string | null>(null);
  const [downloadingExportId, setDownloadingExportId] = useState<string | null>(null);
  const [issuedLinks, setIssuedLinks] = useState<Record<string, ExportDownloadLinkItem>>({});
  const [sizePreview, setSizePreview] = useState<ExportSizePreview | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const loadExportState = useCallback(async () => {
    if (!canView) {
      setLoading(false);
      return;
    }
    setLoadError(null);
    try {
      const data = await getJobExportState(organizationId, job.id);
      setExportState(data);
      setSelectedRevisionId((prev) => {
        if (prev && data.revisions.some((r) => r.id === prev)) {
          return prev;
        }
        return data.current_revision_id ?? data.revisions[0]?.id ?? "";
      });
    } catch (err) {
      setLoadError(
        err instanceof ApiClientError
          ? err.message
          : "Unable to load preflight & export workflow state."
      );
    } finally {
      setLoading(false);
    }
  }, [canView, job.id, organizationId]);

  useEffect(() => {
    void loadExportState();
  }, [loadExportState, syncVersion, job.current_revision_id]);

  useEffect(() => {
    if (!canView || !selectedRevisionId) {
      setSizePreview(null);
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const preview = await getExportSizePreview(organizationId, job.id, {
          revision_id: selectedRevisionId,
          export_format: exportFormat,
          source_dpi_override: sourceDpi === "auto" ? null : Number.parseInt(sourceDpi, 10),
          include_psd_layered: includePsdLayered || exportFormat === "psd_layered",
          include_psd_multichannel: includePsdMultichannel || exportFormat === "psd_multichannel",
          include_tiff_screens: includeTiffScreens || exportFormat === "tiff_plates",
          include_png_plates: includePngPlates,
        });
        if (!cancelled) {
          setSizePreview(preview && Array.isArray(preview.estimates) ? preview : null);
        }
      } catch {
        if (!cancelled) {
          setSizePreview(null);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [
    canView,
    exportFormat,
    includePngPlates,
    includePsdLayered,
    includePsdMultichannel,
    includeTiffScreens,
    job.id,
    organizationId,
    selectedRevisionId,
    sourceDpi,
  ]);

  const selectedSizeEstimate = useMemo(() => {
    if (!sizePreview || !Array.isArray(sizePreview.estimates)) return null;
    if (outputDpi === "native") {
      return sizePreview.estimates.find((e) => e.native_resolution) ?? null;
    }
    const numeric = Number.parseInt(outputDpi, 10);
    return sizePreview.estimates.find((e) => e.output_dpi === numeric) ?? null;
  }, [outputDpi, sizePreview]);

  const activeExportBusy = Boolean(
    exportState?.exports.some((item) => item.status === "queued" || item.status === "running")
  );

  // Poll active background export tasks until settled
  useEffect(() => {
    if (!activeExportBusy || !canView) {
      return;
    }
    let cancelled = false;
    let inFlight = false;
    let consecutiveErrors = 0;
    const timer = window.setInterval(() => {
      if (cancelled || inFlight) {
        return;
      }
      inFlight = true;
      void (async () => {
        try {
          const updated = await getJobExportState(organizationId, job.id);
          if (cancelled) {
            return;
          }
          consecutiveErrors = 0;
          setActionError(null);
          setExportState(updated);
          const stillRunning = updated.exports.some(
            (item) => item.status === "queued" || item.status === "running"
          );
          if (!stillRunning) {
            onActivityRefreshRef.current?.();
          }
        } catch (err) {
          consecutiveErrors += 1;
          const classified = classifyPollingError(err);
          if (classified.terminal || consecutiveErrors >= 5) {
            cancelled = true;
            window.clearInterval(timer);
            setActionError(classified.message);
          }
        } finally {
          inFlight = false;
        }
      })();
    }, 1500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeExportBusy, canView, job.id, organizationId]);

  // Reset warning acknowledgement whenever selected revision changes
  useEffect(() => {
    setWarningAcknowledged(false);
    setActionError(null);
  }, [selectedRevisionId]);

  const selectedRevision = useMemo(
    () => exportState?.revisions.find((r) => r.id === selectedRevisionId) ?? null,
    [exportState?.revisions, selectedRevisionId]
  );

  const activePreflight = useMemo(() => {
    if (!exportState) {
      return null;
    }
    if (selectedRevisionId) {
      const match = exportState.preflight_reports.find(
        (r) => r.revision_id === selectedRevisionId
      );
      if (match) {
        return match;
      }
    }
    return exportState.latest_preflight;
  }, [exportState, selectedRevisionId]);

  const effectiveDirty = Boolean(
    hasUnsavedEditorChanges ||
      exportState?.has_unsaved_editor_changes ||
      exportState?.is_working_draft
  );

  const packageSummaryText = useMemo(() => {
    if (
      exportFormat === "psd_layered" &&
      !includeZipBundle &&
      !includePngPlates &&
      !includeComposite &&
      !includeJsonManifest &&
      !includeCsvManifest
    ) {
      return "Standalone Adobe Photoshop Layered RGB PSD (.psd) — editable transparent layer per separated colour; not a screen-print positive.";
    }
    if (
      exportFormat === "psd_multichannel" &&
      !includeZipBundle &&
      !includePngPlates &&
      !includeComposite &&
      !includeJsonManifest &&
      !includeCsvManifest
    ) {
      return "Standalone Adobe Photoshop Multichannel Spot-Channel PSD (.psd) — dedicated Spot Ink Channel per palette colour in Photoshop's Channels panel; generic spot channels, not calibrated machine-ready screen positives.";
    }
    if (exportFormat === "json_manifest" && !includeZipBundle) {
      return "Standalone JSON metadata manifest (manifest.json).";
    }
    if (exportFormat === "csv_manifest" && !includeZipBundle) {
      return "Standalone CSV per-plate metadata table (manifest.csv).";
    }
    if (exportFormat === "composite_preview" && !includeZipBundle) {
      return "Standalone aligned composite preview PNG (composite_preview.png).";
    }
    const items: string[] = [];
    if (includePngPlates || exportFormat === "png_plates") {
      items.push("Aligned PNG plates (mask + colour PNG per plate)");
    }
    if (includeComposite || exportFormat === "composite_preview") {
      items.push("Composite preview PNG");
    }
    if (includePsdLayered || exportFormat === "psd_layered") {
      items.push("Layered RGB PSD (.psd)");
    }
    if (includePsdMultichannel || exportFormat === "psd_multichannel") {
      items.push("Multichannel Spot-Channel PSD (.psd)");
    }
    if (includeTiffScreens || exportFormat === "tiff_plates") {
      items.push("1-bit TIFF engraving screen per colour");
    }
    if (outputDpi !== "native") {
      items.push(`all screens rendered at ${outputDpi} dpi`);
    }
    if (trapPx > 0) {
      items.push(`${trapPx} px trapping (lighter inks spread under darker)`);
    }
    if (includeJsonManifest || exportFormat === "json_manifest") {
      items.push("JSON manifest");
    }
    if (includeCsvManifest || exportFormat === "csv_manifest") {
      items.push("CSV manifest");
    }
    return items.length > 0
      ? `Validated ZIP bundle containing: ${items.join(", ")}.`
      : "ZIP archive with selected deliverables.";
  }, [
    exportFormat,
    includeComposite,
    includeCsvManifest,
    includeJsonManifest,
    includePngPlates,
    includePsdLayered,
    includePsdMultichannel,
    includeTiffScreens,
    includeZipBundle,
    outputDpi,
    trapPx,
  ]);

  async function handleRunPreflight() {
    if (!canRunPreflight || !selectedRevisionId) {
      return;
    }
    setRunningPreflight(true);
    setActionError(null);
    try {
      const circumference = Number.parseFloat(screenCircumferenceMm);
      const report = await runRevisionPreflight(organizationId, job.id, selectedRevisionId, {
        check_repeat_seams: checkRepeatSeams,
        screen_circumference_mm: Number.isFinite(circumference) ? circumference : null,
      });
      setWarningAcknowledged(false);
      await loadExportState();
      if (report.has_blocking_errors) {
        toast.error(`Preflight found ${report.error_count} blocking error(s).`);
      } else if (report.warning_count > 0) {
        toast.info(`Preflight completed with ${report.warning_count} warning(s).`);
      } else {
        toast.success("Preflight checks passed cleanly.");
      }
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Unable to execute preflight.";
      setActionError(msg);
      toast.error(msg);
    } finally {
      setRunningPreflight(false);
    }
  }

  async function handleCreateExport() {
    if (!canCreateExport || !selectedRevisionId) {
      return;
    }
    setCreatingExport(true);
    setActionError(null);
    try {
      const created = await createRevisionExport(organizationId, job.id, {
        revision_id: selectedRevisionId,
        export_format: exportFormat,
        preflight_report_id: activePreflight?.id ?? null,
        warning_acknowledged: warningAcknowledged,
        include_png_plates: includePngPlates,
        include_composite: includeComposite,
        include_psd_layered: psdEnabled ? includePsdLayered || exportFormat === "psd_layered" : false,
        psd_include_background: psdIncludeBackground,
        include_psd_multichannel: psdMultichannelEnabled
          ? includePsdMultichannel || exportFormat === "psd_multichannel"
          : false,
        psd_spot_solidity: Math.min(100, Math.max(1, Math.round(psdSpotSolidity || 85))),
        psd_spot_channel_mode: psdSpotChannelMode,
        include_tiff_screens: tiffEnabled
          ? includeTiffScreens || exportFormat === "tiff_plates"
          : false,
        tiff_compression: tiffCompression,
        tiff_polarity: tiffPolarity,
        trap_px: Math.min(16, Math.max(0, Math.round(trapPx || 0))),
        ...(outputDpi === "native"
          ? { native_resolution: true }
          : { output_dpi: Number.parseInt(outputDpi, 10) }),
        source_dpi_override: sourceDpi === "auto" ? null : Number.parseInt(sourceDpi, 10),
        include_json_manifest: includeJsonManifest,
        include_csv_manifest: includeCsvManifest,
        include_zip_bundle: includeZipBundle,
        idempotency_key: makeExportIdempotencyKey(),
      });
      await loadExportState();
      onActivityRefresh?.();
      if (created.status === "succeeded") {
        toast.success("Production deliverables packaged and verified.");
      } else if (created.status === "failed") {
        toast.error(created.error_message ?? "Export generation failed.");
      } else {
        toast.info("Export job queued for background packaging.");
      }
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Unable to start export.";
      setActionError(msg);
      toast.error(msg);
    } finally {
      setCreatingExport(false);
    }
  }

  async function handleRetryExport(exportId: string) {
    if (!canCreateExport) {
      return;
    }
    setRetryingExportId(exportId);
    setActionError(null);
    try {
      await retryExport(organizationId, exportId);
      await loadExportState();
      onActivityRefresh?.();
      toast.info("Retry export queued cleanly.");
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Unable to retry export.";
      setActionError(msg);
      toast.error(msg);
    } finally {
      setRetryingExportId(null);
    }
  }

  async function handleDownloadExport(exp: ExportRecordItem) {
    if (!canDownloadExport || !exp.download_available) {
      return;
    }
    setDownloadingExportId(exp.id);
    setActionError(null);
    try {
      const link = await createExportDownloadLink(organizationId, exp.id);
      setIssuedLinks((prev) => ({ ...prev, [exp.id]: link }));
      const resolvedUrl = resolveApiUrl(link.download_url);
      if (typeof document !== "undefined") {
        const anchor = document.createElement("a");
        anchor.href = resolvedUrl;
        anchor.download = link.filename;
        anchor.rel = "noopener noreferrer";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
      }
      onActivityRefresh?.();
      toast.success(`Downloading ${link.filename}`);
    } catch (err) {
      const msg =
        err instanceof ApiClientError ? err.message : "Unable to authorize export download.";
      setActionError(msg);
      toast.error(msg);
    } finally {
      setDownloadingExportId(null);
    }
  }

  if (!canView) {
    return null;
  }

  if (loading) {
    return <SkeletonCard rows={3} label="Loading preflight and export deliverables..." />;
  }

  if (loadError) {
    return (
      <ErrorState
        title="Unable to load export workspace"
        message={loadError}
        onRetry={() => void loadExportState()}
      />
    );
  }

  const revisions = exportState?.revisions ?? [];
  const capabilities = exportState?.capabilities ?? [];
  const psdCapability = capabilities.find((c) => c.format_key === "psd_layered");
  const psdEnabled = Boolean(psdCapability?.enabled);
  const psdMultichannelCapability = capabilities.find(
    (c) => c.format_key === "psd_multichannel"
  );
  const psdMultichannelEnabled = Boolean(psdMultichannelCapability?.enabled);
  const spotSelected =
    psdMultichannelEnabled && (includePsdMultichannel || exportFormat === "psd_multichannel");
  const tiffCapability = capabilities.find((c) => c.format_key === "tiff_plates");
  const tiffEnabled = Boolean(tiffCapability?.enabled);
  const tiffSelected = tiffEnabled && (includeTiffScreens || exportFormat === "tiff_plates");
  const exportsList = exportState?.exports ?? [];
  const preflightForSelected =
    activePreflight && activePreflight.revision_id === selectedRevisionId ? activePreflight : null;
  const warningsNeedAck = Boolean(
    preflightForSelected &&
      preflightForSelected.warning_count > 0 &&
      !preflightForSelected.has_blocking_errors
  );
  const canSubmitExport =
    canCreateExport &&
    Boolean(selectedRevisionId) &&
    !effectiveDirty &&
    Boolean(preflightForSelected) &&
    !preflightForSelected?.has_blocking_errors &&
    (!warningsNeedAck || warningAcknowledged) &&
    !creatingExport &&
    !activeExportBusy;

  const formatOptions = [
    { value: "zip_bundle", label: "ZIP Deliverables Bundle (.zip)" },
    {
      value: "psd_layered",
      label: psdEnabled
        ? "Layered RGB PSD (.psd) for Photoshop"
        : "Layered RGB PSD (.psd) — Disabled",
      disabled: !psdEnabled,
    },
    {
      value: "psd_multichannel",
      label: psdMultichannelEnabled
        ? "Multichannel Spot-Channel PSD (.psd) — Channels Panel"
        : "Multichannel Spot-Channel PSD (.psd) — Disabled",
      disabled: !psdMultichannelEnabled,
    },
    { value: "png_plates", label: "Aligned PNG Plates Package (.zip)" },
    { value: "composite_preview", label: "Composite Preview (.png or inside .zip)" },
    { value: "json_manifest", label: "JSON Manifest (.json or inside .zip)" },
    { value: "csv_manifest", label: "CSV Manifest (.csv or inside .zip)" },
    {
      value: "tiff_plates",
      label: tiffEnabled
        ? "1-bit TIFF Screens for Engraving (.zip)"
        : "1-bit TIFF Screens — Disabled",
      disabled: !tiffEnabled,
    },
  ];

  return (
    <Card>
      <CardHeader
        title="Preflight Validation & Production Deliverables"
        description={`Job "${job.name}" (${job.project_name}) — validate a saved revision and package authorized deliverables.`}
        actions={
          <Badge variant="neutral" monospace>
            {revisions.length} revision{revisions.length === 1 ? "" : "s"}
          </Badge>
        }
      />

      <CardContent className="space-y-5">
        {revisions.length === 0 ? (
          <EmptyState
            title="No saved revisions available to preflight or export"
            description="Analyze colours and generate separation plates first so a traceable job revision exists."
          />
        ) : (
          <>
            {/* Unsaved Editor Working Draft Guard */}
            {effectiveDirty && (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded-md border border-status-warningBorder bg-status-warningBg px-3.5 py-2.5 text-xs text-status-warningText"
              >
                <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                <div>
                  <p className="font-semibold">Unsaved Plate Edits Detected</p>
                  <p className="mt-0.5">
                    Save your active working draft as an immutable revision in the Plate Editor
                    above before running preflight or generating export deliverables.
                  </p>
                </div>
              </div>
            )}

            {/* Revision Selector & Preflight Actions */}
            <div className="grid gap-4 rounded-md border border-border-subtle bg-subtle/40 p-4 md:grid-cols-3 md:items-end">
              <Select
                id={revisionSelectId}
                label="Target Saved Revision"
                value={selectedRevisionId}
                onChange={(e) => setSelectedRevisionId(e.target.value)}
                options={revisions.map((rev) => ({
                  value: rev.id,
                  label: `Rev #${rev.revision_number} (${rev.status})${rev.is_locked ? " [Locked]" : ""}`,
                }))}
              />

              <div className="text-xs text-muted">
                {selectedRevision ? (
                  <div className="space-y-1">
                    <p>
                      <span className="font-semibold text-ink">Algorithm:</span>{" "}
                      <span className="font-mono">
                        {selectedRevision.algorithm_version ?? "unknown"}
                      </span>
                    </p>
                    <p>
                      <span className="font-semibold text-ink">Source Checksum:</span>{" "}
                      <span className="font-mono">
                        {selectedRevision.source_checksum_sha256
                          ? `${selectedRevision.source_checksum_sha256.slice(0, 12)}...`
                          : "missing"}
                      </span>
                    </p>
                  </div>
                ) : (
                  <p>Select a saved revision.</p>
                )}
              </div>

              <div className="flex flex-wrap justify-start gap-2 md:justify-end">
                {canRunPreflight && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    loading={runningPreflight}
                    disabled={!selectedRevisionId || effectiveDirty || runningPreflight}
                    leftIcon={<ShieldIcon className="h-3.5 w-3.5" />}
                    onClick={() => void handleRunPreflight()}
                  >
                    {preflightForSelected ? "Rerun Preflight" : "Run Preflight"}
                  </Button>
                )}
              </div>
            </div>

            {/* Rotary preflight options */}
            {canRunPreflight && (
              <div className="grid gap-3 rounded-md border border-border-subtle bg-subtle/30 p-3 md:grid-cols-2 md:items-end">
                <Checkbox
                  label="Check repeat seams"
                  description="Warn when the artwork edges do not join as a straight or half-drop repeat. Leave off for placement prints."
                  checked={checkRepeatSeams}
                  onChange={(e) => setCheckRepeatSeams(e.target.checked)}
                />
                <Select
                  label="Rotary screen circumference"
                  value={screenCircumferenceMm}
                  onChange={(e) => setScreenCircumferenceMm(e.target.value)}
                  options={[
                    { value: "", label: "Not checked" },
                    { value: "640", label: "640 mm" },
                    { value: "725", label: "725 mm" },
                    { value: "819", label: "819 mm" },
                    { value: "914", label: "914 mm" },
                    { value: "1018", label: "1018 mm" },
                    { value: "1222", label: "1222 mm" },
                  ]}
                  hint="Checks that the vertical repeat (from the artwork DPI) divides the screen circumference."
                />
              </div>
            )}

            {/* Preflight Report Findings */}
            <div className="space-y-3 rounded-md border border-border-subtle p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-ink">Structural Preflight Report</h3>
                  <p className="text-xs text-muted">
                    Generic structural validation only; not physical press-quality certification.
                  </p>
                </div>
                {preflightForSelected ? (
                  <Badge variant={getPreflightBadge(preflightForSelected).variant} dot>
                    {getPreflightBadge(preflightForSelected).label}
                  </Badge>
                ) : (
                  <Badge variant="neutral">Not checked for this revision</Badge>
                )}
              </div>

              {preflightForSelected ? (
                <div className="space-y-2">
                  <ul className="divide-y divide-border-subtle rounded border border-border-subtle bg-surface">
                    {preflightForSelected.checks.map((chk, idx) => (
                      <li
                        key={`${chk.check_id}-${idx}`}
                        className="flex flex-col gap-1 px-3 py-2 text-xs sm:flex-row sm:items-start sm:justify-between sm:gap-3"
                      >
                        <div className="space-y-0.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono font-semibold text-ink">{chk.check_id}</span>
                            <Badge
                              variant={
                                chk.status === "error"
                                  ? "danger"
                                  : chk.status === "warning"
                                    ? "warning"
                                    : "success"
                              }
                            >
                              {chk.status.toUpperCase()}
                            </Badge>
                            {chk.affected_asset && (
                              <span className="font-mono text-[11px] text-muted">
                                {chk.affected_asset}
                              </span>
                            )}
                          </div>
                          <p className="text-ink">{chk.message}</p>
                          {chk.recommended_action && (
                            <p className="text-muted">Action: {chk.recommended_action}</p>
                          )}
                        </div>
                        <span className="text-[11px] text-muted sm:shrink-0">
                          {chk.blocks_export ? "Blocks export" : "Non-blocking"}
                        </span>
                      </li>
                    ))}
                  </ul>

                  {warningsNeedAck && (
                    <div className="rounded border border-status-warningBorder bg-status-warningBg px-3 py-1">
                      <Checkbox
                        label="Acknowledge preflight warnings before export"
                        description="Warnings remain recorded on the export audit record."
                        checked={warningAcknowledged}
                        onChange={(e) => setWarningAcknowledged(e.target.checked)}
                      />
                    </div>
                  )}
                </div>
              ) : (
                <p className="text-xs text-muted">
                  Run structural preflight on the selected revision before creating production
                  deliverables.
                </p>
              )}
            </div>

            {/* Export Options & Format Capabilities */}
            <div className="space-y-4 rounded-md border border-border-subtle p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-ink">Export Options & Deliverables</h3>
                  <p className="text-xs text-muted">
                    Generic raster deliverables and colour metadata for review only; not certified
                    machine-ready positives.
                  </p>
                </div>
              </div>

              <div className="grid gap-4 md:grid-cols-2">
                <Select
                  id={formatSelectId}
                  label="Deliverable Mode"
                  value={exportFormat}
                  onChange={(e) => {
                    const nextFmt = e.target.value as ExportFormat;
                    setExportFormat(nextFmt);
                    if (nextFmt === "psd_layered") {
                      setIncludePsdLayered(true);
                      setIncludePsdMultichannel(false);
                      setIncludePngPlates(false);
                      setIncludeComposite(false);
                      setIncludeJsonManifest(false);
                      setIncludeCsvManifest(false);
                      setIncludeZipBundle(false);
                    } else if (nextFmt === "psd_multichannel") {
                      setIncludePsdMultichannel(true);
                      setIncludePsdLayered(false);
                      setIncludePngPlates(false);
                      setIncludeComposite(false);
                      setIncludeJsonManifest(false);
                      setIncludeCsvManifest(false);
                      setIncludeZipBundle(false);
                    } else if (nextFmt === "tiff_plates") {
                      setIncludeTiffScreens(true);
                      setIncludeZipBundle(true);
                    } else if (nextFmt === "zip_bundle" || nextFmt === "png_plates") {
                      if (
                        exportFormat === "psd_layered" ||
                        exportFormat === "psd_multichannel"
                      ) {
                        setIncludePngPlates(true);
                        setIncludeComposite(true);
                        setIncludeJsonManifest(true);
                        setIncludeCsvManifest(true);
                      }
                      setIncludeZipBundle(true);
                    }
                  }}
                  options={formatOptions}
                  disabled={!canCreateExport}
                />

                <div className="rounded border border-border-subtle bg-subtle/40 px-3 py-2.5 text-xs">
                  <p className="font-semibold text-ink">Package Summary</p>
                  <p className="mt-1 text-muted">{packageSummaryText}</p>
                </div>
              </div>

              <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
                <Checkbox
                  label="Aligned PNG Plates"
                  description="Per-plate ink mask (binary or soft-alpha) + colour PNG"
                  checked={includePngPlates || exportFormat === "png_plates"}
                  disabled={!canCreateExport || exportFormat === "png_plates"}
                  onChange={(e) => setIncludePngPlates(e.target.checked)}
                />
                <Checkbox
                  label="Composite Preview PNG"
                  description="Reconstructed from visible plates"
                  checked={includeComposite || exportFormat === "composite_preview"}
                  disabled={!canCreateExport || exportFormat === "composite_preview"}
                  onChange={(e) => setIncludeComposite(e.target.checked)}
                />
                <Checkbox
                  label="Layered RGB PSD (.psd)"
                  description="Editable RGB layer per separated colour for Adobe Photoshop; not a screen-print positive"
                  checked={psdEnabled && (includePsdLayered || exportFormat === "psd_layered")}
                  disabled={!canCreateExport || !psdEnabled || exportFormat === "psd_layered"}
                  onChange={(e) => setIncludePsdLayered(e.target.checked)}
                />
                <Checkbox
                  label="PSD Reference Background"
                  description="Optional white bottom layer inside Photoshop .psd"
                  checked={
                    psdIncludeBackground &&
                    psdEnabled &&
                    (includePsdLayered || exportFormat === "psd_layered")
                  }
                  disabled={
                    !canCreateExport ||
                    !psdEnabled ||
                    !(includePsdLayered || exportFormat === "psd_layered")
                  }
                  onChange={(e) => setPsdIncludeBackground(e.target.checked)}
                />
                <Checkbox
                  label="Multichannel Spot-Channel PSD (.psd)"
                  description="One named Spot Ink Channel per palette colour in Photoshop's Channels panel; not a calibrated RIP screen positive"
                  checked={spotSelected}
                  disabled={
                    !canCreateExport ||
                    !psdMultichannelEnabled ||
                    exportFormat === "psd_multichannel"
                  }
                  onChange={(e) => setIncludePsdMultichannel(e.target.checked)}
                />
                <Checkbox
                  label="1-bit TIFF Screens (engraving)"
                  description="One 1-bit TIFF per rotary screen at the artwork DPI, for laser / wax / inkjet engravers"
                  checked={tiffSelected}
                  disabled={!canCreateExport || !tiffEnabled || exportFormat === "tiff_plates"}
                  onChange={(e) => setIncludeTiffScreens(e.target.checked)}
                />
                <Checkbox
                  label="JSON Manifest"
                  description="Structured plate & colour metadata"
                  checked={includeJsonManifest || exportFormat === "json_manifest"}
                  disabled={!canCreateExport || exportFormat === "json_manifest"}
                  onChange={(e) => setIncludeJsonManifest(e.target.checked)}
                />
                <Checkbox
                  label="CSV Manifest"
                  description="Tabular plate summary spreadsheet"
                  checked={includeCsvManifest || exportFormat === "csv_manifest"}
                  disabled={!canCreateExport || exportFormat === "csv_manifest"}
                  onChange={(e) => setIncludeCsvManifest(e.target.checked)}
                />
                <Checkbox
                  label="Package into ZIP Archive"
                  description="Checksum-validated compressed bundle"
                  checked={
                    includeZipBundle ||
                    exportFormat === "zip_bundle" ||
                    exportFormat === "png_plates"
                  }
                  disabled={
                    !canCreateExport ||
                    exportFormat === "zip_bundle" ||
                    exportFormat === "png_plates"
                  }
                  onChange={(e) => setIncludeZipBundle(e.target.checked)}
                />
              </div>

              {psdMultichannelEnabled && (
                <div className="rounded border border-status-infoBorder bg-status-infoBg px-3 py-2 text-xs text-status-infoText">
                  <p className="font-semibold">Adobe Photoshop Channels Panel Tip</p>
                  <p className="mt-0.5">
                    Select <strong>Multichannel Spot-Channel PSD (.psd)</strong> directly to open
                    all separated palette colours as individual named Spot Ink Channels in
                    Photoshop&apos;s <strong>Channels</strong> panel. Converting a Layered RGB PSD
                    via <em>Image &gt; Mode &gt; Multichannel</em> flattens RGB layers into
                    3–4 CMY channels instead of preserving K spot channels.
                  </p>
                </div>
              )}

              {spotSelected && (
                <div className="grid gap-4 rounded border border-border-subtle bg-subtle/30 p-3 md:grid-cols-2">
                  <Select
                    label="Spot Channel Structure"
                    value={psdSpotChannelMode}
                    onChange={(e) =>
                      setPsdSpotChannelMode(
                        e.target.value === "rgb_plus_spot" ? "rgb_plus_spot" : "multichannel"
                      )
                    }
                    options={[
                      {
                        value: "multichannel",
                        label: "Multichannel Only (ColorMode=7, Spot Ink Channels Only)",
                      },
                      {
                        value: "rgb_plus_spot",
                        label: "RGB Preview + Named Spot Channels (ColorMode=3)",
                      },
                    ]}
                    disabled={!canCreateExport}
                  />
                  <Input
                    label="Spot Ink Solidity (%)"
                    type="number"
                    min={1}
                    max={100}
                    value={psdSpotSolidity}
                    onChange={(e) => {
                      const raw = Number.parseInt(e.target.value, 10);
                      if (Number.isFinite(raw)) {
                        setPsdSpotSolidity(Math.min(100, Math.max(1, raw)));
                      }
                    }}
                    disabled={!canCreateExport}
                    hint="On-screen ink opacity (1-100%); spot data uses 0=100% ink density (review file only, not a calibrated press profile)."
                  />
                </div>
              )}

              {/* Production resolution: screens are re-rendered with sub-pixel edges */}
              <div className="grid gap-4 rounded border border-border-subtle bg-subtle/30 p-3 md:grid-cols-2">
                <Select
                  label="Output Resolution"
                  value={outputDpi}
                  onChange={(e) => setOutputDpi(e.target.value)}
                  options={[
                    { value: "300", label: "300 dpi (production standard)" },
                    { value: "600", label: "600 dpi" },
                    { value: "1200", label: "1200 dpi" },
                    { value: "native", label: "Native artwork resolution" },
                  ]}
                  disabled={!canCreateExport}
                  hint="All screens, TIFFs and PSDs are rendered at this resolution at the design's print size. Edges are rebuilt from the artwork's anti-aliasing, so curves stay smooth instead of becoming pixel staircases."
                />
                <Select
                  label="Source Artwork Resolution"
                  value={sourceDpi}
                  onChange={(e) => setSourceDpi(e.target.value)}
                  options={[
                    { value: "auto", label: "Auto (from file, else 72 dpi)" },
                    { value: "72", label: "72 dpi" },
                    { value: "96", label: "96 dpi" },
                    { value: "150", label: "150 dpi" },
                    { value: "200", label: "200 dpi" },
                    { value: "300", label: "300 dpi" },
                  ]}
                  disabled={!canCreateExport || outputDpi === "native"}
                  hint="Sets the print size. Override when the file was saved with a wrong or missing resolution."
                />
                {selectedSizeEstimate && (
                  <div
                    className={`rounded border px-3 py-2 text-xs md:col-span-2 ${
                      selectedSizeEstimate.allowed
                        ? "border-border-subtle bg-surface text-secondary"
                        : "border-red-500/40 bg-red-500/10 text-red-200"
                    }`}
                  >
                    <p className="font-medium text-primary">
                      Estimated output:{" "}
                      {selectedSizeEstimate.output_width.toLocaleString()} ×{" "}
                      {selectedSizeEstimate.output_height.toLocaleString()} px (
                      {selectedSizeEstimate.megapixels.toFixed(1)} MP) · ~
                      {formatByteSize(selectedSizeEstimate.estimated_file_bytes)} · est. RAM ~
                      {selectedSizeEstimate.estimated_peak_ram_mb} MB
                    </p>
                    {!selectedSizeEstimate.allowed && selectedSizeEstimate.blocking_reason && (
                      <p className="mt-1">
                        {selectedSizeEstimate.blocking_reason}{" "}
                        {selectedSizeEstimate.recommendation ?? ""}
                      </p>
                    )}
                  </div>
                )}
              </div>

              {/* Rotary production: trapping applies to every production deliverable */}
              <div className="grid gap-4 rounded border border-border-subtle bg-subtle/30 p-3 md:grid-cols-3">
                <Select
                  label="Trapping (registration overlap)"
                  value={String(trapPx)}
                  onChange={(e) => {
                    const raw = Number.parseInt(e.target.value, 10);
                    setTrapPx(Number.isFinite(raw) ? raw : 0);
                  }}
                  options={[
                    { value: "0", label: "Off — knock-out (no overlap)" },
                    { value: "1", label: "1 px" },
                    { value: "2", label: "2 px" },
                    { value: "3", label: "3 px" },
                    { value: "4", label: "4 px" },
                    { value: "6", label: "6 px" },
                    { value: "8", label: "8 px" },
                  ]}
                  disabled={!canCreateExport}
                  hint="Lighter inks spread under darker neighbours so registration drift never shows bare fabric. The saved separation is not changed."
                />
                {tiffSelected && (
                  <>
                    <Select
                      label="TIFF Compression"
                      value={tiffCompression}
                      onChange={(e) =>
                        setTiffCompression(
                          e.target.value === "lzw"
                            ? "lzw"
                            : e.target.value === "none"
                              ? "none"
                              : "group4"
                        )
                      }
                      options={[
                        { value: "group4", label: "CCITT Group 4 (standard for 1-bit)" },
                        { value: "lzw", label: "LZW" },
                        { value: "none", label: "Uncompressed" },
                      ]}
                      disabled={!canCreateExport}
                    />
                    <Select
                      label="Screen Polarity"
                      value={tiffPolarity}
                      onChange={(e) =>
                        setTiffPolarity(e.target.value === "ink_white" ? "ink_white" : "ink_black")
                      }
                      options={[
                        { value: "ink_black", label: "Ink black on white (positive)" },
                        { value: "ink_white", label: "Ink white on black (negative)" },
                      ]}
                      disabled={!canCreateExport}
                    />
                  </>
                )}
              </div>

              {/* Disabled / Contract-Gated Formats (CONF-05, FR-EXP-012) */}
              {capabilities.some((c) => !c.enabled) && (
                <div className="space-y-1.5 rounded border border-border-subtle bg-subtle/30 p-3">
                  <p className="text-xs font-semibold text-ink">
                    Unsupported / Contract-Gated Formats
                  </p>
                  <div className="grid gap-2 md:grid-cols-2">
                    {capabilities
                      .filter((c) => !c.enabled)
                      .map((cap) => (
                        <div
                          key={cap.format_key}
                          aria-disabled="true"
                          className="rounded border border-border-subtle bg-surface/70 px-3 py-2 opacity-75"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-medium text-ink">{cap.label}</span>
                            <Badge variant="neutral">Disabled</Badge>
                          </div>
                          {cap.disabled_reason && (
                            <p className="mt-1 text-[11px] text-muted">{cap.disabled_reason}</p>
                          )}
                        </div>
                      ))}
                  </div>
                </div>
              )}

              {actionError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded border border-status-dangerBorder bg-status-dangerBg px-3 py-2 text-xs text-status-dangerText"
                >
                  <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{actionError}</span>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-subtle pt-3">
                <p className="text-xs text-muted">
                  Every export links strictly to immutable Rev #{selectedRevision?.revision_number ?? "?"}.
                </p>
                {canCreateExport ? (
                  <Button
                    type="button"
                    variant="primary"
                    size="sm"
                    loading={creatingExport}
                    disabled={!canSubmitExport}
                    leftIcon={<FileIcon className="h-3.5 w-3.5" />}
                    onClick={() => void handleCreateExport()}
                  >
                    Create Export Deliverables
                  </Button>
                ) : (
                  <Badge variant="neutral">Read-only export permissions</Badge>
                )}
              </div>
            </div>

            {/* Export Jobs & Protected Downloads */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-ink">Export Packages & Downloads</h3>
                <Badge variant="neutral">{exportsList.length}</Badge>
              </div>

              {exportsList.length === 0 ? (
                <p className="rounded border border-border-subtle bg-subtle/30 px-3.5 py-3 text-xs text-muted">
                  No production export packages created for this job yet.
                </p>
              ) : (
                <div className="space-y-3">
                  {exportsList.map((exp) => {
                    const badge = getExportStatusBadge(exp.status);
                    const issued = issuedLinks[exp.id];
                    const busy = exp.status === "queued" || exp.status === "running";
                    const canvasInfo =
                      exp.manifest_summary &&
                      typeof exp.manifest_summary.canvas === "object" &&
                      exp.manifest_summary.canvas !== null
                        ? (exp.manifest_summary.canvas as Record<string, unknown>)
                        : null;

                    return (
                      <div
                        key={exp.id}
                        className="space-y-2.5 rounded-md border border-border-subtle bg-surface p-3.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <StatusMark
                              status={
                                exp.status === "succeeded"
                                  ? "done"
                                  : exp.status === "failed"
                                    ? "failed"
                                    : exp.status === "cancelled"
                                      ? "cancelled"
                                      : exp.status === "running"
                                        ? "running"
                                        : "pending"
                              }
                              size={16}
                            />
                            <span className="font-mono text-xs font-semibold text-ink">
                              {exp.primary_filename ?? `${exp.export_format} package`}
                            </span>
                            <Badge variant={badge.variant} dot>
                              {badge.label}
                            </Badge>
                            {exp.revision_number !== null && (
                              <Badge variant="neutral" monospace>
                                Rev #{exp.revision_number}
                              </Badge>
                            )}
                            {exp.retry_count > 0 && (
                              <Badge variant="info" monospace>
                                Retry #{exp.retry_count}
                              </Badge>
                            )}
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            {exp.retryable && canCreateExport && (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                loading={retryingExportId === exp.id}
                                leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
                                onClick={() => void handleRetryExport(exp.id)}
                              >
                                Retry Export
                              </Button>
                            )}
                            {exp.download_available && canDownloadExport && (
                              <Button
                                type="button"
                                size="sm"
                                variant="primary"
                                loading={downloadingExportId === exp.id}
                                leftIcon={<DownloadIcon className="h-3.5 w-3.5" />}
                                onClick={() => void handleDownloadExport(exp)}
                              >
                                Download Package
                              </Button>
                            )}
                          </div>
                        </div>

                        {busy && (
                          <div className="space-y-1">
                            <div className="flex justify-between text-xs text-muted">
                              <span>Stage: {exp.progress_stage ?? exp.status}</span>
                              <span className="font-mono">{exp.progress_percent ?? 0}%</span>
                            </div>
                            <progress
                              aria-label="Export build progress"
                              className="ts-progress"
                              max={100}
                              value={
                                exp.status === "queued" ? undefined : (exp.progress_percent ?? 20)
                              }
                            />
                          </div>
                        )}

                        {exp.status === "failed" && exp.error_message && (
                          <div
                            role="alert"
                            className="flex items-start gap-2 rounded border border-status-dangerBorder bg-status-dangerBg px-3 py-2 text-xs text-status-dangerText"
                          >
                            <AlertCircleIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                            <span>
                              {exp.error_code ? `(${exp.error_code}) ` : ""}
                              {exp.error_message}
                            </span>
                          </div>
                        )}

                        {exp.status === "succeeded" && (
                          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
                            <span className="inline-flex items-center gap-1 text-ink">
                              <CheckCircleIcon className="h-3.5 w-3.5 text-status-successText" />
                              Integrity verified
                            </span>
                            {exp.file_size_bytes !== null && (
                              <span>Size: {formatByteSize(exp.file_size_bytes)}</span>
                            )}
                            {exp.deliverable_files_count !== null && (
                              <span>Files: {exp.deliverable_files_count}</span>
                            )}
                            {canvasInfo && (
                              <span className="font-mono">
                                {String(canvasInfo.width)}x{String(canvasInfo.height)} px
                              </span>
                            )}
                            {exp.checksum_sha256 && (
                              <span className="font-mono">
                                SHA-256: {exp.checksum_sha256.slice(0, 12)}...
                              </span>
                            )}
                            {exp.completed_at && (
                              <span>Built: {formatTimestamp(exp.completed_at)}</span>
                            )}
                          </div>
                        )}

                        {issued && (
                          <p className="text-[11px] text-muted">
                            Authorized private download link active (expires in{" "}
                            {issued.expires_in_seconds}s at {formatTimestamp(issued.expires_at)}).
                          </p>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
