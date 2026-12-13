"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";

import { EmptyState, ErrorState, SkeletonCard } from "@/components/feedback/states";
import { StatusMark } from "@/components/react-bits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { AlertCircleIcon, CheckCircleIcon, RefreshIcon } from "@/components/ui/icons";
import { Checkbox } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { PlateEditorWorkspace } from "@/features/projects/plate-editor-workspace";
import {
  ApiClientError,
  cancelSeparationRun,
  classifyPollingError,
  getJobSeparationState,
  getSeparationSetDetail,
  retrySeparationRun,
  startJobSeparation,
} from "@/services/api-client";
import type {
  JobDetail,
  JobSeparationState,
  MaskRepresentation,
  ProcessingRunItem,
  SeparationMatchingRule,
  SeparationSetDetail,
} from "@/types/api";

export interface SeparationPanelProps {
  organizationId: string;
  job: JobDetail;
  canGenerateSeparations: boolean;
  canEditPlates: boolean;
  canView: boolean;
  paletteSyncVersion?: number;
  onActivityRefresh?: () => void;
  onUnsavedChangesChange?: (dirty: boolean) => void;
}

function getRunBadge(status: ProcessingRunItem["status"]): {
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

function makeSepIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `sep-${crypto.randomUUID()}`;
  }
  return `sep-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * Phase 8 & Phase 9 Separation Generation + Focused Three-Column Plate Viewer & Editor (`SRS FR-SEP / FR-EDIT`).
 */
export function SeparationPanel({
  organizationId,
  job,
  canGenerateSeparations,
  canEditPlates,
  canView,
  paletteSyncVersion = 0,
  onActivityRefresh,
  onUnsavedChangesChange,
}: SeparationPanelProps) {
  const toast = useToast();
  const toastRef = useRef(toast);
  toastRef.current = toast;
  const onActivityRefreshRef = useRef(onActivityRefresh);
  onActivityRefreshRef.current = onActivityRefresh;

  const matchingRuleId = useId();
  const toleranceId = useId();
  const maskModeId = useId();
  const maskModeDescId = useId();
  const speckleCleanupId = useId();
  const speckleCleanupDescId = useId();

  const [sepState, setSepState] = useState<JobSeparationState | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [matchingRule, setMatchingRule] = useState<SeparationMatchingRule>("nearest_cielab");
  const [maskRepresentation, setMaskRepresentation] = useState<MaskRepresentation>("binary");
  const [minSpecklePx, setMinSpecklePx] = useState<number>(4);
  const [toleranceChoice, setToleranceChoice] = useState<string>("none");
  const [ignoreTransparent, setIgnoreTransparent] = useState<boolean>(true);
  const userTouchedRuleRef = useRef(false);
  const userTouchedMaskRef = useRef(false);
  const userTouchedSpeckleRef = useRef(false);

  const [submitting, setSubmitting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string>("");

  const [activeSet, setActiveSet] = useState<SeparationSetDetail | null>(null);
  const [hasUnsavedEditorChanges, setHasUnsavedEditorChanges] = useState(false);
  const [confirmRegenOpen, setConfirmRegenOpen] = useState(false);

  useEffect(() => {
    const dirtyFromSet = Boolean(activeSet?.has_unsaved_edits || activeSet?.is_working_draft);
    onUnsavedChangesChange?.(hasUnsavedEditorChanges || dirtyFromSet);
  }, [activeSet, hasUnsavedEditorChanges, onUnsavedChangesChange]);

  const loadSeparationState = useCallback(async () => {
    if (!canView) {
      setLoading(false);
      return;
    }
    setLoadError(null);
    try {
      const data = await getJobSeparationState(organizationId, job.id);
      setSepState(data);
      if (!userTouchedRuleRef.current && data.active_separation_set?.settings_json?.matching_rule) {
        const savedRule = data.active_separation_set.settings_json.matching_rule;
        if (savedRule === "exact_rgb" || savedRule === "nearest_cielab") {
          setMatchingRule(savedRule);
        }
      }
      if (!userTouchedMaskRef.current) {
        if (data.active_separation_set) {
          setMaskRepresentation(data.active_separation_set.mask_representation);
        } else {
          // Rotary screens are engraved from 1-bit masks: binary is the production default.
          setMaskRepresentation(data.config.supported_mask_representation ?? "binary");
        }
      }
      if (!userTouchedSpeckleRef.current) {
        if (data.active_separation_set && typeof data.active_separation_set.settings_json?.min_speckle_px === "number") {
          setMinSpecklePx(Number(data.active_separation_set.settings_json.min_speckle_px));
        } else if (data.confirmed_palette_analysis_mode === "exact") {
          setMinSpecklePx(0);
        } else {
          setMinSpecklePx(data.config.default_min_speckle_px ?? 4);
        }
      }
      if (data.active_separation_set) {
        const nextSet = data.active_separation_set;
        setActiveSet((prev) => {
          if (prev && data.separation_sets.some((s) => s.id === prev.id)) {
            return prev.id === nextSet.id ? nextSet : prev;
          }
          return nextSet;
        });
      } else {
        setActiveSet(null);
      }
    } catch (err) {
      setLoadError(
        err instanceof ApiClientError ? err.message : "Unable to load colour separation state."
      );
    } finally {
      setLoading(false);
    }
  }, [canView, job.id, organizationId]);

  useEffect(() => {
    void loadSeparationState();
  }, [loadSeparationState, job.source_asset?.id, paletteSyncVersion]);

  const latestRun = sepState?.latest_run ?? null;
  const activeRunId =
    latestRun && (latestRun.status === "queued" || latestRun.status === "running")
      ? latestRun.id
      : null;

  // Poll active separation run progress cleanly without overlapping requests
  useEffect(() => {
    if (!activeRunId) {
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
          const updated = await getJobSeparationState(organizationId, job.id);
          if (cancelled) {
            return;
          }
          consecutiveErrors = 0;
          setSubmitError(null);
          setSepState(updated);
          if (
            updated.latest_run &&
            updated.latest_run.status !== "queued" &&
            updated.latest_run.status !== "running"
          ) {
            window.clearInterval(timer);
            if (updated.active_separation_set) {
              setActiveSet(updated.active_separation_set);
            }
            if (updated.latest_run.status === "succeeded") {
              setStatusMessage(
                `Separation complete: ${updated.active_separation_set?.plate_count ?? 0} aligned plates generated.`
              );
              toastRef.current.success("Separation plates generated cleanly.");
            } else if (updated.latest_run.status === "failed") {
              setStatusMessage(updated.latest_run.error_message ?? "Separation failed.");
              toastRef.current.error(updated.latest_run.error_message ?? "Separation failed.");
            } else if (updated.latest_run.status === "cancelled") {
              setStatusMessage("Separation run was cancelled.");
            }
            onActivityRefreshRef.current?.();
          }
        } catch (err) {
          consecutiveErrors += 1;
          const classified = classifyPollingError(err);
          if (classified.terminal || consecutiveErrors >= 5) {
            cancelled = true;
            window.clearInterval(timer);
            setSubmitError(classified.message);
            setStatusMessage(classified.message);
            toastRef.current.error(classified.message);
          }
        } finally {
          inFlight = false;
        }
      })();
    }, 1000);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeRunId, job.id, organizationId]);

  async function executeStartSeparation() {
    if (!canGenerateSeparations || submitting || activeRunId) {
      return;
    }
    setSubmitting(true);
    setSubmitError(null);
    const parsedTol = toleranceChoice === "none" ? null : Number.parseFloat(toleranceChoice);
    try {
      const effectiveMask = matchingRule === "exact_rgb" ? "binary" : maskRepresentation;
      const effectiveSpeckle = matchingRule === "exact_rgb" ? 0 : minSpecklePx;
      const run = await startJobSeparation(organizationId, job.id, {
        palette_id: sepState?.confirmed_palette_id ?? null,
        matching_rule: matchingRule,
        mask_representation: effectiveMask,
        min_speckle_px: effectiveSpeckle,
        tolerance_delta_e: parsedTol !== null && Number.isFinite(parsedTol) ? parsedTol : null,
        ignore_transparent: ignoreTransparent,
        idempotency_key: makeSepIdempotencyKey(),
      });
      setStatusMessage(`Separation ${run.status}.`);
      const refreshed = await getJobSeparationState(organizationId, job.id);
      setSepState(refreshed);
      if (refreshed.active_separation_set && run.status === "succeeded") {
        setActiveSet(refreshed.active_separation_set);
        setStatusMessage(
          `Separation completed: ${refreshed.active_separation_set.plate_count} aligned plates ready.`
        );
        toast.success(
          `Generated ${refreshed.active_separation_set.plate_count} aligned separation plates.`
        );
      } else if (run.status === "failed") {
        setSubmitError(run.error_message ?? "Separation failed.");
        toast.error(run.error_message ?? "Separation failed.");
      }
      onActivityRefresh?.();
    } catch (err) {
      const msg =
        err instanceof ApiClientError ? err.message : "Unable to start colour separation.";
      setSubmitError(msg);
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  }

  function handleStartSeparationClick() {
    if (hasUnsavedEditorChanges) {
      setConfirmRegenOpen(true);
      return;
    }
    void executeStartSeparation();
  }

  async function handleCancelRun() {
    if (!canGenerateSeparations || !latestRun || cancelling) {
      return;
    }
    setCancelling(true);
    try {
      await cancelSeparationRun(organizationId, job.id, latestRun.id);
      const refreshed = await getJobSeparationState(organizationId, job.id);
      setSepState(refreshed);
      setStatusMessage("Separation run cancelled cleanly.");
      toast.info("Separation run cancelled.");
      onActivityRefresh?.();
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to cancel run.");
    } finally {
      setCancelling(false);
    }
  }

  async function handleRetryRun() {
    if (!canGenerateSeparations || !latestRun || retrying) {
      return;
    }
    setRetrying(true);
    setSubmitError(null);
    try {
      await retrySeparationRun(organizationId, job.id, latestRun.id);
      const refreshed = await getJobSeparationState(organizationId, job.id);
      setSepState(refreshed);
      if (refreshed.active_separation_set && refreshed.latest_run?.status === "succeeded") {
        setActiveSet(refreshed.active_separation_set);
        setStatusMessage("Retried separation completed cleanly.");
        toast.success("Separation completed.");
      }
      onActivityRefresh?.();
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Unable to retry separation.";
      setSubmitError(msg);
      toast.error(msg);
    } finally {
      setRetrying(false);
    }
  }

  async function handleSelectRevisionSet(sepSetId: string) {
    try {
      const detail = await getSeparationSetDetail(organizationId, job.id, sepSetId);
      setActiveSet(detail);
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to load revision plates.");
    }
  }

  function handleActiveSetUpdated(updated: SeparationSetDetail) {
    setActiveSet(updated);
    setSepState((prev) => {
      if (!prev) {
        return prev;
      }
      const existingSummaryIdx = prev.separation_sets.findIndex((s) => s.id === updated.id);
      const nextSummary = {
        ...updated,
      };
      const nextSets =
        existingSummaryIdx >= 0
          ? prev.separation_sets.map((s) => (s.id === updated.id ? nextSummary : s))
          : [nextSummary, ...prev.separation_sets];
      return {
        ...prev,
        active_separation_set: updated,
        separation_sets: nextSets,
      };
    });
  }

  function handleSeparationStateReplaced(nextState: JobSeparationState) {
    setSepState(nextState);
    setActiveSet(nextState.active_separation_set);
    onActivityRefreshRef.current?.();
  }

  if (!canView) {
    return null;
  }

  if (loading) {
    return <SkeletonCard rows={4} label="Loading colour separation workspace..." />;
  }

  if (loadError) {
    return (
      <ErrorState
        title="Unable to load separations"
        message={loadError}
        onRetry={() => void loadSeparationState()}
      />
    );
  }

  const hasConfirmedPalette = Boolean(sepState?.confirmed_palette_id);
  const runBadge = latestRun ? getRunBadge(latestRun.status) : null;
  const activeRunBusy = Boolean(
    latestRun && (latestRun.status === "queued" || latestRun.status === "running")
  );

  return (
    <Card>
      <CardHeader
        title="Separation Engine & Plate Workspace"
        description="Generate aligned soft anti-aliased or solid spot masks linked to your confirmed palette, then inspect and edit plates non-destructively."
        actions={
          runBadge ? (
            <Badge variant={runBadge.variant} dot>
              {runBadge.label}
            </Badge>
          ) : undefined
        }
      />
      <CardContent className="space-y-5">
        {/* Polite screen-reader live announcement region outside toolbars */}
        <div role="status" aria-live="polite" className="visually-hidden">
          {statusMessage}
        </div>

        {/* Palette prerequisite / input validation callout */}
        {!job.source_asset ? (
          <EmptyState
            title="Source artwork required"
            description="Upload artwork before generating colour separation masks."
          />
        ) : !hasConfirmedPalette ? (
          <div className="flex items-start gap-2 rounded-md border border-status-warningBorder bg-status-warningBg px-3.5 py-2.5 text-xs text-status-warningText">
            <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <p className="font-medium">Confirmed palette required</p>
              <p>
                Review swatches above and click <strong>Confirm Palette</strong> before generating
                authoritative aligned plate masks.
              </p>
            </div>
          </div>
        ) : (
          <div className="flex items-start gap-2 rounded-md border border-status-infoBorder bg-status-infoBg px-3.5 py-2.5 text-xs text-status-infoText">
            <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <p>
              Confirmed palette linked to immutable source{" "}
              <span className="font-mono">{job.source_asset.checksum_sha256.slice(0, 12)}…</span> (
              {job.source_asset.width} × {job.source_asset.height} px). Previous revisions remain
              untouched on re-run or plate edits.
            </p>
          </div>
        )}

        {/* Deterministic Matching Rules & Generation Controls */}
        <div className="space-y-3 rounded-md border border-border-subtle bg-subtle/40 p-4">
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <label htmlFor={matchingRuleId} className="block text-xs font-medium text-ink">
                Pixel-to-Palette Matching Rule
              </label>
              <select
                id={matchingRuleId}
                value={matchingRule}
                disabled={!canGenerateSeparations || activeRunBusy || submitting}
                onChange={(e) => {
                  const nextRule = e.target.value as SeparationMatchingRule;
                  userTouchedRuleRef.current = true;
                  setMatchingRule(nextRule);
                  if (!userTouchedMaskRef.current) {
                    setMaskRepresentation(
                      nextRule === "exact_rgb"
                        ? "binary"
                        : (sepState?.config.supported_mask_representation ?? "binary")
                    );
                  }
                  if (!userTouchedSpeckleRef.current) {
                    setMinSpecklePx(
                      nextRule === "exact_rgb"
                        ? 0
                        : (sepState?.config.default_min_speckle_px ?? 4)
                    );
                  }
                }}
                className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2.5 text-xs text-ink"
              >
                <option value="nearest_cielab">
                  Nearest CIE L*a*b* (Recommended — assigns near/AA pixels)
                </option>
                <option value="exact_rgb">Exact RGB Match (Strict indexed pixels only)</option>
              </select>
            </div>

            <div className="space-y-1">
              <label htmlFor={toleranceId} className="block text-xs font-medium text-ink">
                Colour Distance Cutoff (Tolerance)
              </label>
              <select
                id={toleranceId}
                value={toleranceChoice}
                disabled={!canGenerateSeparations || activeRunBusy || submitting}
                onChange={(e) => setToleranceChoice(e.target.value)}
                className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2.5 text-xs text-ink"
              >
                <option value="none">Unrestricted (Assign all visible pixels)</option>
                <option value="2.5">Tight (ΔE ≤ 2.5)</option>
                <option value="5.0">Balanced (ΔE ≤ 5.0)</option>
                <option value="12.0">Broad (ΔE ≤ 12.0)</option>
              </select>
            </div>

            <div className="space-y-1">
              <label htmlFor={maskModeId} className="block text-xs font-medium text-ink">
                Screen Output Mode
              </label>
              <select
                id={maskModeId}
                aria-describedby={maskModeDescId}
                value={matchingRule === "exact_rgb" ? "binary" : maskRepresentation}
                disabled={!canGenerateSeparations || activeRunBusy || submitting || matchingRule === "exact_rgb"}
                onChange={(e) => {
                  userTouchedMaskRef.current = true;
                  setMaskRepresentation(e.target.value as MaskRepresentation);
                }}
                className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2.5 text-xs text-ink"
              >
                <option value="binary">
                  Rotary Screens — 1-bit solid (Recommended for engraving)
                </option>
                <option value="grayscale">
                  Soft-Edge Preview — 0–255 anti-aliased (not for engraving)
                </option>
              </select>
              <p id={maskModeDescId} className="text-[11px] text-muted">
                {matchingRule === "exact_rgb"
                  ? "Exact RGB Match strictly outputs solid 0/255 indexed masks."
                  : maskRepresentation === "grayscale"
                    ? "Overlapping soft masks for on-screen review or halftone workflows. Rotary screens need 1-bit output."
                    : "Every pixel goes to exactly one screen. Anti-aliased edges, JPEG halos and scan noise are resolved, and hairlines and small dots are kept."}
              </p>
            </div>

            <div className="space-y-1">
              <label htmlFor={speckleCleanupId} className="block text-xs font-medium text-ink">
                Minimum Engravable Feature
              </label>
              <select
                id={speckleCleanupId}
                aria-describedby={speckleCleanupDescId}
                value={matchingRule === "exact_rgb" ? "0" : String(minSpecklePx)}
                disabled={!canGenerateSeparations || activeRunBusy || submitting || matchingRule === "exact_rgb"}
                onChange={(e) => {
                  userTouchedSpeckleRef.current = true;
                  const parsed = Number.parseInt(e.target.value, 10);
                  setMinSpecklePx(Number.isFinite(parsed) ? parsed : 4);
                }}
                className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2.5 text-xs text-ink"
              >
                {(sepState?.config.supported_min_speckle_px ?? [0, 2, 4, 8, 16]).map((pxOpt) => (
                  <option key={pxOpt} value={String(pxOpt)}>
                    {pxOpt === 0
                      ? "0 px (Off — keep every pixel as separated)"
                      : pxOpt === 2
                        ? "2 px (Fine — high-mesh screens)"
                        : pxOpt === 4
                          ? "4 px (Standard — Recommended)"
                          : pxOpt === 8
                            ? "8 px (Coarse — low-mesh / high-DPI files)"
                            : `${pxOpt} px (Very coarse — very high-DPI files)`}
                  </option>
                ))}
              </select>
              <p id={speckleCleanupDescId} className="text-[11px] text-muted">
                Islands and pinholes smaller than this are merged into their surroundings. Accent dots and hairlines with clear colour evidence are kept.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <Checkbox
              label="Exclude transparent background pixels"
              description="Pixels below alpha threshold map to 0 on all plate masks and remain transparent in composite."
              checked={ignoreTransparent}
              disabled={!canGenerateSeparations || activeRunBusy || submitting}
              onChange={(e) => setIgnoreTransparent(e.target.checked)}
            />

            {canGenerateSeparations && (
              <div className="flex flex-wrap items-center gap-2">
                {activeRunBusy && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    loading={cancelling}
                    onClick={() => void handleCancelRun()}
                  >
                    Cancel Run
                  </Button>
                )}
                {(latestRun?.status === "failed" || latestRun?.status === "cancelled") && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    loading={retrying}
                    leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
                    onClick={() => void handleRetryRun()}
                  >
                    Retry Separation
                  </Button>
                )}
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  loading={submitting}
                  disabled={!job.source_asset || !hasConfirmedPalette || activeRunBusy}
                  onClick={handleStartSeparationClick}
                >
                  Generate Separation Plates
                </Button>
              </div>
            )}
          </div>

          {latestRun && (activeRunBusy || latestRun.status === "failed") && (
            <div className="space-y-1.5 border-t border-border-subtle pt-3">
              {activeRunBusy && (
                <>
                  <div className="flex items-center justify-between text-xs text-muted">
                    <span className="inline-flex items-center gap-2 text-ink">
                      <StatusMark
                        status={latestRun.status === "queued" ? "pending" : "running"}
                        progress={
                          latestRun.status === "running" && latestRun.progress_percent !== null
                            ? latestRun.progress_percent / 100
                            : undefined
                        }
                        size={16}
                      />
                      <span>Stage: {latestRun.progress_stage ?? "queued"}</span>
                    </span>
                    <span className="font-mono">{latestRun.progress_percent ?? 0}%</span>
                  </div>
                  <progress
                    aria-label="Separation generation progress"
                    className="ts-progress"
                    max={100}
                    value={
                      latestRun.status === "queued" ? undefined : (latestRun.progress_percent ?? 0)
                    }
                  />
                </>
              )}
              {latestRun.status === "failed" && latestRun.error_message && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded border border-status-dangerBorder bg-status-dangerBg px-3 py-2 text-xs text-status-dangerText"
                >
                  <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    {latestRun.error_code ? `(${latestRun.error_code}) ` : ""}
                    {latestRun.error_message}
                  </span>
                </div>
              )}
            </div>
          )}

          {submitError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded border border-status-dangerBorder bg-status-dangerBg px-3 py-2 text-xs text-status-dangerText"
            >
              <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{submitError}</span>
            </div>
          )}
        </div>

        {activeSet?.validation_summary &&
          (activeSet.validation_summary.quality_status !== "passed" ||
            activeSet.validation_summary.issues.length > 0) && (
            <div
              role="status"
              className={
                activeSet.validation_summary.quality_status === "failed"
                  ? "flex items-start gap-2 rounded-md border border-status-dangerBorder bg-status-dangerBg px-3.5 py-2.5 text-xs text-status-dangerText"
                  : "flex items-start gap-2 rounded-md border border-status-warningBorder bg-status-warningBg px-3.5 py-2.5 text-xs text-status-warningText"
              }
            >
              <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="space-y-0.5">
                <p className="font-medium">
                  Separation Quality:{" "}
                  {activeSet.validation_summary.quality_status.toUpperCase()}
                </p>
                {activeSet.validation_summary.issues.slice(0, 2).map((issue) => (
                  <p key={issue.code}>{issue.message}</p>
                ))}
              </div>
            </div>
          )}

        {/* Focused Phase 9 Three-Column Plate Viewer & Editor Workspace */}
        {activeSet && sepState && (
          <PlateEditorWorkspace
            organizationId={organizationId}
            job={job}
            sepState={sepState}
            activeSet={activeSet}
            canEditPlates={canEditPlates}
            onActiveSetUpdated={handleActiveSetUpdated}
            onSelectRevisionSet={handleSelectRevisionSet}
            onSeparationStateReplaced={handleSeparationStateReplaced}
            onDirtyChange={setHasUnsavedEditorChanges}
            onActivityRefresh={onActivityRefresh}
            onStatusAnnouncement={setStatusMessage}
          />
        )}
      </CardContent>

      <ConfirmDialog
        open={confirmRegenOpen}
        onCancel={() => setConfirmRegenOpen(false)}
        onConfirm={() => {
          setConfirmRegenOpen(false);
          void executeStartSeparation();
        }}
        tone="danger"
        title="Generate a fresh separation while unsaved edits exist?"
        description="Your current working draft has unsaved plate edits. Generating a fresh separation creates a new baseline revision and preserves your draft in revision history."
        confirmLabel="Generate New Baseline"
      />
    </Card>
  );
}
