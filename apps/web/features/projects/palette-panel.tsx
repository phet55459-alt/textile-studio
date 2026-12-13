"use client";

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";

import { EmptyState, ErrorState, Skeleton } from "@/components/feedback/states";
import { StatusMark } from "@/components/react-bits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  AlertCircleIcon,
  AlertTriangleIcon,
  CheckCircleIcon,
  EditIcon,
  InfoIcon,
  RefreshIcon,
  TrashIcon,
} from "@/components/ui/icons";
import { Checkbox, Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { formatTimestamp } from "@/features/projects/formatters";
import { PlateInspector } from "@/features/projects/plate-inspector";
import { cn } from "@/lib/cn";
import {
  ApiClientError,
  addPaletteEntry,
  classifyPollingError,
  getJobAnalysisState,
  getProcessingRun,
  mergePaletteEntries,
  removePaletteEntry,
  reorderPaletteEntries,
  retryProcessingRun,
  startJobAnalysis,
  updatePalette,
  updatePaletteEntry,
} from "@/services/api-client";
import type {
  AnalysisMode,
  ExtractionStrategy,
  JobAnalysisState,
  JobDetail,
  PaletteDetail,
  PaletteEntryItem,
  ProcessingRunItem,
} from "@/types/api";

export interface PalettePanelProps {
  organizationId: string;
  job: JobDetail;
  canAnalyze: boolean;
  canView: boolean;
  onActivityRefresh?: () => void;
}

function getRunStatusBadge(status: ProcessingRunItem["status"]): {
  label: string;
  variant: "neutral" | "info" | "success" | "danger" | "warning";
} {
  switch (status) {
    case "queued":
      return { label: "Queued", variant: "warning" };
    case "running":
      return { label: "Processing", variant: "info" };
    case "succeeded":
      return { label: "Completed", variant: "success" };
    case "failed":
      return { label: "Failed", variant: "danger" };
    default:
      return { label: "Cancelled", variant: "neutral" };
  }
}

function formatStageLabel(stage: string | null): string {
  if (!stage) {
    return "Preparing analysis task";
  }
  return stage.replaceAll("_", " ");
}

function isImeConfirmingEnter(event: React.KeyboardEvent<HTMLInputElement>): boolean {
  return event.nativeEvent.isComposing || event.keyCode === 229;
}

function hexToRgbString(hex: string): string | null {
  const cleaned = hex.trim().replace(/^#/, "");
  if (!/^[0-9a-fA-F]{6}$/.test(cleaned)) {
    return null;
  }
  const r = Number.parseInt(cleaned.slice(0, 2), 16);
  const g = Number.parseInt(cleaned.slice(2, 4), 16);
  const b = Number.parseInt(cleaned.slice(4, 6), 16);
  return `rgb(${r}, ${g}, ${b})`;
}

function makeSubmissionIdempotencyKey(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * Deterministic colour analysis controls, task progress polling, failed run retry,
 * reproducibility provenance, non-ink disclaimer, and interactive palette management.
 */
export function PalettePanel({
  organizationId,
  job,
  canAnalyze,
  canView,
  onActivityRefresh,
}: PalettePanelProps) {
  const toast = useToast();
  const toastRef = useRef(toast);
  toastRef.current = toast;
  const onActivityRefreshRef = useRef(onActivityRefresh);
  onActivityRefreshRef.current = onActivityRefresh;
  const handledTerminalRunsRef = useRef<Set<string>>(new Set());
  const requestInFlightRef = useRef(false);
  const hasUserSelectedModeRef = useRef(false);
  const explicitExactAssetIdRef = useRef<string | null>(null);
  const initializedJobIdRef = useRef<string | null>(null);
  const lastSourceAssetIdRef = useRef<string | null>(null);

  const modeGroupId = useId();
  const targetSliderId = useId();
  const strategySelectId = useId();
  const paletteSelectId = useId();

  const [analysisState, setAnalysisState] = useState<JobAnalysisState | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [selectedMode, setSelectedMode] = useState<AnalysisMode>("exact");
  const selectedModeRef = useRef<AnalysisMode>(selectedMode);
  selectedModeRef.current = selectedMode;
  const [targetColours, setTargetColours] = useState<number>(12);
  const [extractionStrategy, setExtractionStrategy] = useState<ExtractionStrategy>("auto");
  // Auto ink detection is the default: it finds outline / accent inks and drops blend
  // artefacts, so most designs need no manual palette work.
  const [autoColourCount, setAutoColourCount] = useState<boolean>(true);
  const [ignoreTransparent, setIgnoreTransparent] = useState<boolean>(true);
  const [ignoreBorderBackground, setIgnoreBorderBackground] = useState<boolean>(false);
  const [respectLocked, setRespectLocked] = useState<boolean>(true);
  const [customPaletteName, setCustomPaletteName] = useState<string>("");

  const [submittingRun, setSubmittingRun] = useState(false);
  const [retryingRun, setRetryingRun] = useState(false);
  const [runSubmitError, setRunSubmitError] = useState<string | null>(null);
  const [statusAnnouncement, setStatusAnnouncement] = useState<string>("");

  const [selectedPaletteId, setSelectedPaletteId] = useState<string | null>(null);
  const [inspectedEntryId, setInspectedEntryId] = useState<string | null>(null);

  // Palette rename state
  const [renamingPalette, setRenamingPalette] = useState(false);
  const [paletteNameDraft, setPaletteNameDraft] = useState("");
  const [savingPaletteMeta, setSavingPaletteMeta] = useState(false);

  // Inline entry editing state
  const [editingEntryId, setEditingEntryId] = useState<string | null>(null);
  const [entryNameDraft, setEntryNameDraft] = useState("");
  const [entryHexDraft, setEntryHexDraft] = useState("");
  const [entryEditError, setEntryEditError] = useState<string | null>(null);
  const [busyEntryId, setBusyEntryId] = useState<string | null>(null);

  // Merge selection & confirmation dialog state
  const [mergeSelectedIds, setMergeSelectedIds] = useState<string[]>([]);
  const [mergeDialogOpen, setMergeDialogOpen] = useState(false);
  const [mergeTargetId, setMergeTargetId] = useState<string>("");
  const [mergeNameDraft, setMergeNameDraft] = useState<string>("");
  const [merging, setMerging] = useState(false);

  // Remove confirmation dialog state
  const [removeCandidate, setRemoveCandidate] = useState<PaletteEntryItem | null>(null);
  const [removing, setRemoving] = useState(false);

  const loadState = useCallback(
    async (opts?: { silent?: boolean }) => {
      if (!canView) {
        setLoading(false);
        return;
      }
      if (!opts?.silent) {
        setLoading(true);
      }
      setLoadError(null);
      try {
        const data = await getJobAnalysisState(organizationId, job.id);
        setAnalysisState(data);
        const currentAssetId = data.source_asset?.id ?? job.source_asset?.id ?? null;
        const isNewJob = initializedJobIdRef.current !== job.id;
        const isReplacedAsset =
          !isNewJob &&
          currentAssetId !== null &&
          lastSourceAssetIdRef.current !== null &&
          lastSourceAssetIdRef.current !== currentAssetId;
        initializedJobIdRef.current = job.id;
        lastSourceAssetIdRef.current = currentAssetId;

        if (isNewJob) {
          hasUserSelectedModeRef.current = false;
          explicitExactAssetIdRef.current = null;
          if (data.exceeds_exact_limit) {
            setSelectedMode("quantized");
          } else if (data.latest_palette) {
            setSelectedMode(data.latest_palette.analysis_mode);
          } else {
            setSelectedMode("exact");
          }
        } else if (isReplacedAsset) {
          explicitExactAssetIdRef.current = null;
          setCustomPaletteName("");
          setRunSubmitError(null);
          setRespectLocked(false);
          setInspectedEntryId(null);
          setMergeSelectedIds([]);
          setEditingEntryId(null);
          // Never revert Quantized back to Exact when artwork is replaced; default newly
          // uploaded high-colour artwork cleanly to Quantized unless user picks Exact on it.
          if (selectedModeRef.current !== "quantized" && data.exceeds_exact_limit) {
            hasUserSelectedModeRef.current = false;
            setSelectedMode("quantized");
          }
        } else if (
          data.exceeds_exact_limit &&
          selectedModeRef.current !== "quantized" &&
          explicitExactAssetIdRef.current !== currentAssetId
        ) {
          hasUserSelectedModeRef.current = false;
          setSelectedMode("quantized");
        } else if (!hasUserSelectedModeRef.current) {
          if (data.exceeds_exact_limit) {
            setSelectedMode("quantized");
          } else if (data.latest_palette) {
            setSelectedMode(data.latest_palette.analysis_mode);
          }
        }
        setTargetColours((prev) => {
          if (data.latest_palette?.target_colour_count) {
            return data.latest_palette.target_colour_count;
          }
          return prev === 12 ? data.config.default_target_colours : prev;
        });
        setIgnoreTransparent((prev) =>
          data.latest_palette ? data.latest_palette.ignore_transparent : prev
        );
        setIgnoreBorderBackground(() => {
          const matchesCurrentAsset =
            data.latest_palette &&
            (!currentAssetId ||
              !data.latest_palette.source_asset_id ||
              data.latest_palette.source_asset_id === currentAssetId);
          if (
            matchesCurrentAsset &&
            data.latest_palette &&
            typeof data.latest_palette.settings_json?.ignore_border_background === "boolean"
          ) {
            return Boolean(data.latest_palette.settings_json.ignore_border_background);
          }
          return false;
        });
        setSelectedPaletteId((prev) => {
          if (!isReplacedAsset && prev && data.palettes.some((p) => p.id === prev)) {
            return prev;
          }
          return data.latest_palette?.id ?? null;
        });
      } catch (err) {
        setLoadError(
          err instanceof ApiClientError ? err.message : "Unable to load colour analysis state."
        );
      } finally {
        if (!opts?.silent) {
          setLoading(false);
        }
      }
    },
    [canView, job.id, organizationId]
  );

  useEffect(() => {
    void loadState();
  }, [loadState, job.source_asset?.id]);

  // Poll active queued/running run cleanly with stable dependencies & single-notification guarantee
  const latestRun = analysisState?.latest_run ?? null;
  const activeRunId =
    latestRun && (latestRun.status === "queued" || latestRun.status === "running")
      ? latestRun.id
      : null;

  useEffect(() => {
    if (!activeRunId) {
      return;
    }
    let cancelled = false;
    let tickInFlight = false;
    let consecutiveErrors = 0;

    const timer = window.setInterval(() => {
      if (cancelled || tickInFlight) {
        return;
      }
      tickInFlight = true;
      void (async () => {
        try {
          const updated = await getProcessingRun(organizationId, activeRunId);
          if (cancelled) {
            return;
          }
          consecutiveErrors = 0;
          setRunSubmitError(null);
          setAnalysisState((prev) => (prev ? { ...prev, latest_run: updated } : prev));
          if (updated.status === "succeeded" || updated.status === "failed") {
            cancelled = true;
            window.clearInterval(timer);

            const refreshed = await getJobAnalysisState(organizationId, job.id);
            setAnalysisState(refreshed);
            if (refreshed.latest_palette) {
              setSelectedPaletteId(refreshed.latest_palette.id);
              setSelectedMode(refreshed.latest_palette.analysis_mode);
            }
            onActivityRefreshRef.current?.();

            if (!handledTerminalRunsRef.current.has(updated.id)) {
              handledTerminalRunsRef.current.add(updated.id);
              if (updated.status === "succeeded") {
                setRunSubmitError(null);
                const count = refreshed.latest_palette?.entries.length ?? 0;
                setStatusAnnouncement(`Colour analysis completed with ${count} swatches.`);
                toastRef.current.success(
                  `Colour analysis complete (${count} swatch${count === 1 ? "" : "es"}).`
                );
              } else {
                const errText = updated.error_message ?? "Colour analysis failed.";
                setStatusAnnouncement(`Colour analysis failed: ${errText}`);
                toastRef.current.error(errText);
              }
            }
          }
        } catch (err) {
          consecutiveErrors += 1;
          const classified = classifyPollingError(err);
          if (classified.terminal || consecutiveErrors >= 5) {
            cancelled = true;
            window.clearInterval(timer);
            setRunSubmitError(classified.message);
            setStatusAnnouncement(classified.message);
            toastRef.current.error(classified.message);
          }
        } finally {
          tickInFlight = false;
        }
      })();
    }, 900);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeRunId, job.id, organizationId]);

  const activePalette: PaletteDetail | null = useMemo(() => {
    if (!analysisState || analysisState.palettes.length === 0) {
      return null;
    }
    return (
      analysisState.palettes.find((item) => item.id === selectedPaletteId) ??
      analysisState.latest_palette
    );
  }, [analysisState, selectedPaletteId]);

  function replacePaletteInState(updated: PaletteDetail) {
    setAnalysisState((prev) => {
      if (!prev) {
        return prev;
      }
      const nextPalettes = prev.palettes.map((item) => (item.id === updated.id ? updated : item));
      const nextLatest = prev.latest_palette?.id === updated.id ? updated : prev.latest_palette;
      return { ...prev, palettes: nextPalettes, latest_palette: nextLatest };
    });
  }

  async function handlePinColourToPalette(colour: {
    hex_value: string;
    rgb_r?: number;
    rgb_g?: number;
    rgb_b?: number;
    display_name?: string | null;
  }) {
    if (!activePalette || !canAnalyze) {
      return;
    }
    try {
      const updated = await addPaletteEntry(organizationId, job.id, activePalette.id, {
        hex_value: colour.hex_value,
        rgb_r: colour.rgb_r,
        rgb_g: colour.rgb_g,
        rgb_b: colour.rgb_b,
        display_name: colour.display_name ?? null,
        is_locked: true,
      });
      replacePaletteInState(updated);
      onActivityRefreshRef.current?.();
      setStatusAnnouncement(
        `Pinned ${colour.display_name ?? colour.hex_value} (${colour.hex_value}) as a locked plate.`
      );
      toastRef.current.success(`Pinned ${colour.hex_value} as locked plate.`);
    } catch (err) {
      toastRef.current.error(
        err instanceof ApiClientError ? err.message : "Unable to pin colour to palette."
      );
    }
  }

  async function handleStartAnalysis(overrideMode?: AnalysisMode, overrideTargetCount?: number) {
    if (!canAnalyze || !job.source_asset || requestInFlightRef.current || activeRunId) {
      return;
    }
    const modeToRun = overrideMode ?? selectedMode;
    const useAutoCount =
      modeToRun === "quantized" && overrideTargetCount === undefined && autoColourCount;
    const resolvedTarget =
      modeToRun === "quantized"
        ? useAutoCount
          ? null
          : (overrideTargetCount ?? targetColours)
        : null;
    if (overrideMode !== undefined) {
      hasUserSelectedModeRef.current = true;
      setSelectedMode(overrideMode);
    }
    if (overrideTargetCount !== undefined) {
      setAutoColourCount(false);
      setTargetColours(overrideTargetCount);
    }
    requestInFlightRef.current = true;
    setSubmittingRun(true);
    setRunSubmitError(null);
    const idempotencyKey = makeSubmissionIdempotencyKey(`analysis-${modeToRun}`);
    try {
      const run = await startJobAnalysis(organizationId, job.id, {
        mode: modeToRun,
        target_colour_count: resolvedTarget,
        strategy: extractionStrategy,
        auto_colour_count: useAutoCount,
        source_asset_id: job.source_asset.id,
        ignore_transparent: ignoreTransparent,
        ignore_border_background: ignoreBorderBackground,
        respect_locked_colours: respectLocked,
        palette_name: customPaletteName.trim() || null,
        idempotency_key: idempotencyKey,
      });
      setStatusAnnouncement(`Colour analysis ${run.status}.`);
      setAnalysisState((prev) => (prev ? { ...prev, latest_run: run } : prev));
      // Immediately inspect updated job state in case worker already finished fast
      const refreshed = await getJobAnalysisState(organizationId, job.id);
      setAnalysisState(refreshed);
      const currentRun = refreshed.latest_run;
      if (
        currentRun &&
        (currentRun.status === "succeeded" || currentRun.status === "failed") &&
        !handledTerminalRunsRef.current.has(currentRun.id)
      ) {
        handledTerminalRunsRef.current.add(currentRun.id);
        if (currentRun.status === "succeeded" && refreshed.latest_palette) {
          setSelectedPaletteId(refreshed.latest_palette.id);
          setSelectedMode(refreshed.latest_palette.analysis_mode);
          setRunSubmitError(null);
          setStatusAnnouncement(
            `Colour analysis completed with ${refreshed.latest_palette.entries.length} swatches.`
          );
          toastRef.current.success(
            `Extracted ${refreshed.latest_palette.entries.length} palette colour${refreshed.latest_palette.entries.length === 1 ? "" : "s"}.`
          );
        } else if (currentRun.status === "failed") {
          const errMsg = currentRun.error_message ?? "Colour analysis failed.";
          setStatusAnnouncement(errMsg);
          toastRef.current.error(errMsg);
        }
      } else if (currentRun?.status === "queued" || currentRun?.status === "running") {
        toastRef.current.info("Colour analysis queued.");
      }
      onActivityRefreshRef.current?.();
    } catch (err) {
      const message =
        err instanceof ApiClientError ? err.message : "Unable to start colour analysis.";
      setRunSubmitError(message);
      toastRef.current.error(message);
    } finally {
      requestInFlightRef.current = false;
      setSubmittingRun(false);
    }
  }

  async function handleRetryFailedRun(runId: string) {
    if (!canAnalyze || requestInFlightRef.current || activeRunId) {
      return;
    }
    requestInFlightRef.current = true;
    setRetryingRun(true);
    setRunSubmitError(null);
    try {
      const retried = await retryProcessingRun(organizationId, runId);
      setAnalysisState((prev) => (prev ? { ...prev, latest_run: retried } : prev));
      const refreshed = await getJobAnalysisState(organizationId, job.id);
      setAnalysisState(refreshed);
      const currentRun = refreshed.latest_run;
      if (
        currentRun &&
        (currentRun.status === "succeeded" || currentRun.status === "failed") &&
        !handledTerminalRunsRef.current.has(currentRun.id)
      ) {
        handledTerminalRunsRef.current.add(currentRun.id);
        if (currentRun.status === "succeeded" && refreshed.latest_palette) {
          setSelectedPaletteId(refreshed.latest_palette.id);
          setSelectedMode(refreshed.latest_palette.analysis_mode);
          toastRef.current.success("Retried analysis completed successfully.");
        } else if (currentRun.status === "failed") {
          toastRef.current.error(currentRun.error_message ?? "Retried analysis failed.");
        }
      } else {
        toastRef.current.info("Analysis retry queued.");
      }
      onActivityRefreshRef.current?.();
    } catch (err) {
      const message =
        err instanceof ApiClientError ? err.message : "Unable to retry failed analysis run.";
      toastRef.current.error(message);
    } finally {
      requestInFlightRef.current = false;
      setRetryingRun(false);
    }
  }

  async function handleSavePaletteName() {
    if (!activePalette || !canAnalyze) {
      return;
    }
    const trimmed = paletteNameDraft.trim();
    if (!trimmed) {
      return;
    }
    setSavingPaletteMeta(true);
    try {
      const updated = await updatePalette(organizationId, activePalette.id, { name: trimmed });
      replacePaletteInState(updated);
      setRenamingPalette(false);
      toast.success("Palette renamed.");
      onActivityRefresh?.();
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to rename palette.");
    } finally {
      setSavingPaletteMeta(false);
    }
  }

  async function handleToggleConfirmPalette() {
    if (!activePalette || !canAnalyze) {
      return;
    }
    setSavingPaletteMeta(true);
    try {
      const updated = await updatePalette(organizationId, activePalette.id, {
        is_confirmed: !activePalette.is_confirmed,
      });
      replacePaletteInState(updated);
      toast.success(
        updated.is_confirmed ? "Palette confirmed for separation preparation." : "Palette reopened."
      );
      onActivityRefresh?.();
    } catch (err) {
      toast.error(
        err instanceof ApiClientError ? err.message : "Unable to update palette confirmation."
      );
    } finally {
      setSavingPaletteMeta(false);
    }
  }

  function startEditingEntry(entry: PaletteEntryItem) {
    setEditingEntryId(entry.id);
    setEntryNameDraft(entry.display_name);
    setEntryHexDraft(entry.hex_value);
    setEntryEditError(null);
  }

  async function handleSaveEntryEdit(entry: PaletteEntryItem) {
    if (!activePalette || !canAnalyze) {
      return;
    }
    const trimmedName = entryNameDraft.trim();
    const trimmedHex = entryHexDraft.trim().toUpperCase();
    if (!trimmedName) {
      setEntryEditError("Display name is required.");
      return;
    }
    if (!/^#[0-9A-F]{6}$/.test(trimmedHex)) {
      setEntryEditError("Enter a valid 6-digit #RRGGBB hex colour value.");
      return;
    }

    const payload: { display_name?: string; hex_value?: string } = {};
    if (trimmedName !== entry.display_name) {
      payload.display_name = trimmedName;
    }
    if (!entry.is_locked && trimmedHex !== entry.hex_value.toUpperCase()) {
      payload.hex_value = trimmedHex;
    }
    if (Object.keys(payload).length === 0) {
      setEditingEntryId(null);
      return;
    }

    setBusyEntryId(entry.id);
    setEntryEditError(null);
    try {
      const updated = await updatePaletteEntry(organizationId, activePalette.id, entry.id, payload);
      replacePaletteInState(updated);
      setEditingEntryId(null);
      toast.success("Swatch updated.");
      onActivityRefresh?.();
    } catch (err) {
      setEntryEditError(
        err instanceof ApiClientError ? err.message : "Unable to save swatch changes."
      );
    } finally {
      setBusyEntryId(null);
    }
  }

  async function handlePatchEntryFlags(
    entry: PaletteEntryItem,
    patch: { is_selected?: boolean; is_locked?: boolean }
  ) {
    if (!activePalette || !canAnalyze) {
      return;
    }
    setBusyEntryId(entry.id);
    try {
      const updated = await updatePaletteEntry(organizationId, activePalette.id, entry.id, patch);
      replacePaletteInState(updated);
      onActivityRefresh?.();
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to update swatch state.");
    } finally {
      setBusyEntryId(null);
    }
  }

  async function handleMoveEntry(index: number, direction: -1 | 1) {
    if (!activePalette || !canAnalyze) {
      return;
    }
    const targetIndex = index + direction;
    if (targetIndex < 0 || targetIndex >= activePalette.entries.length) {
      return;
    }
    const ids = activePalette.entries.map((item) => item.id);
    const [moved] = ids.splice(index, 1);
    if (!moved) {
      return;
    }
    ids.splice(targetIndex, 0, moved);

    setBusyEntryId(moved);
    try {
      const updated = await reorderPaletteEntries(organizationId, activePalette.id, ids);
      replacePaletteInState(updated);
      onActivityRefresh?.();
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to reorder swatches.");
    } finally {
      setBusyEntryId(null);
    }
  }

  function toggleMergeCheckbox(entryId: string) {
    setMergeSelectedIds((prev) =>
      prev.includes(entryId) ? prev.filter((id) => id !== entryId) : [...prev, entryId]
    );
  }

  function openMergeDialog() {
    if (!activePalette || mergeSelectedIds.length < 2) {
      return;
    }
    const orderedSelected = activePalette.entries.filter((item) =>
      mergeSelectedIds.includes(item.id)
    );
    const firstLocked = orderedSelected.find((item) => item.is_locked);
    const defaultTarget = firstLocked ?? orderedSelected[0];
    if (!defaultTarget) {
      return;
    }
    setMergeTargetId(defaultTarget.id);
    setMergeNameDraft(defaultTarget.display_name);
    setMergeDialogOpen(true);
  }

  async function handleConfirmMerge() {
    if (!activePalette || mergeSelectedIds.length < 2 || !mergeTargetId) {
      return;
    }
    setMerging(true);
    try {
      const updated = await mergePaletteEntries(organizationId, activePalette.id, {
        entry_ids: mergeSelectedIds,
        target_entry_id: mergeTargetId,
        display_name: mergeNameDraft.trim() || null,
        confirm: true,
      });
      replacePaletteInState(updated);
      setMergeSelectedIds([]);
      setMergeDialogOpen(false);
      toast.success("Merged selected swatches.");
      onActivityRefresh?.();
    } catch (err) {
      toast.error(
        err instanceof ApiClientError ? err.message : "Unable to merge selected swatches."
      );
    } finally {
      setMerging(false);
    }
  }

  async function handleConfirmRemove() {
    if (!activePalette || !removeCandidate) {
      return;
    }
    setRemoving(true);
    try {
      const updated = await removePaletteEntry(
        organizationId,
        activePalette.id,
        removeCandidate.id
      );
      replacePaletteInState(updated);
      setMergeSelectedIds((prev) => prev.filter((id) => id !== removeCandidate.id));
      setRemoveCandidate(null);
      toast.success(`Removed "${removeCandidate.display_name}".`);
      onActivityRefresh?.();
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to remove palette swatch.");
    } finally {
      setRemoving(false);
    }
  }

  if (!canView) {
    return null;
  }

  if (loading) {
    return (
      <Card>
        <CardHeader title="Colour Analysis & Palette" />
        <CardContent>
          <Skeleton className="h-28 w-full" />
        </CardContent>
      </Card>
    );
  }

  if (loadError || !analysisState) {
    return (
      <Card>
        <CardHeader title="Colour Analysis & Palette" />
        <CardContent>
          <ErrorState
            title="Unable to load colour analysis"
            message={loadError ?? "Analysis state could not be loaded."}
            onRetry={() => void loadState()}
          />
        </CardContent>
      </Card>
    );
  }

  const config = analysisState.config;
  const isRunActive = Boolean(activeRunId);
  const hasActiveExactFailureBanner = Boolean(
    job.source_asset &&
    latestRun &&
    latestRun.status === "failed" &&
    latestRun.error_code === "EXACT_COLOUR_LIMIT_EXCEEDED" &&
    (!latestRun.source_asset_id || latestRun.source_asset_id === job.source_asset.id)
  );
  const sliderStyle = {
    "--attr-min": config.min_target_colours,
    "--attr-max": config.max_target_colours,
    "--control-value": targetColours,
  } as CSSProperties;

  const mergeCandidates = activePalette
    ? activePalette.entries.filter((item) => mergeSelectedIds.includes(item.id))
    : [];

  return (
    <Card>
      <CardHeader
        title="Colour Analysis & Palette"
        description="Inspect colour distributions deterministically in Exact mode or reduce near-colours with explicit user-controlled Quantization."
        actions={
          activePalette ? (
            <Badge variant={activePalette.is_confirmed ? "success" : "neutral"} dot>
              {activePalette.is_confirmed ? "Palette Confirmed" : "Draft Palette"}
            </Badge>
          ) : (
            <Badge variant="neutral">Not Analyzed</Badge>
          )
        }
      />

      <CardContent className="space-y-5">
        <div role="status" aria-live="polite" className="visually-hidden">
          {statusAnnouncement}
        </div>

        {!job.source_asset ? (
          <EmptyState
            title="Source artwork required for analysis"
            description="Upload a PNG or JPEG artwork file above before running colour extraction or palette reduction."
          />
        ) : (
          <>
            {/* Mode choice and reproducible parameters */}
            <fieldset
              aria-labelledby={modeGroupId}
              className="space-y-3 rounded-md border border-border-subtle bg-subtle/40 p-4"
            >
              <legend
                id={modeGroupId}
                className="px-1 text-xs font-semibold uppercase tracking-wider text-muted"
              >
                Analysis Mode & Parameters
              </legend>

              <div className="grid gap-3 md:grid-cols-2">
                <label
                  className={cn(
                    "flex cursor-pointer items-start gap-3 rounded-md border bg-surface p-3 transition-colors",
                    selectedMode === "exact"
                      ? "border-accent ring-1 ring-accent"
                      : "border-border-subtle hover:border-border"
                  )}
                >
                  <input
                    type="radio"
                    name={`analysis-mode-${job.id}`}
                    value="exact"
                    checked={selectedMode === "exact"}
                    disabled={!canAnalyze || isRunActive}
                    onChange={() => {
                      hasUserSelectedModeRef.current = true;
                      explicitExactAssetIdRef.current =
                        analysisState?.source_asset?.id ?? job.source_asset?.id ?? null;
                      setSelectedMode("exact");
                    }}
                    className="ts-checkbox mt-1 h-4 w-4"
                  />
                  <div className="space-y-0.5 text-sm">
                    <span className="block font-medium text-ink">Exact colour extraction</span>
                    <span className="block text-xs text-muted">
                      Preserves exact original pixel values with no pixel modification. Suitable for
                      flat or indexed artwork (limit {config.max_exact_colours} unique colours).
                    </span>
                  </div>
                </label>

                <label
                  className={cn(
                    "flex cursor-pointer items-start gap-3 rounded-md border bg-surface p-3 transition-colors",
                    selectedMode === "quantized"
                      ? "border-accent ring-1 ring-accent"
                      : "border-border-subtle hover:border-border"
                  )}
                >
                  <input
                    type="radio"
                    name={`analysis-mode-${job.id}`}
                    value="quantized"
                    checked={selectedMode === "quantized"}
                    disabled={!canAnalyze || isRunActive}
                    onChange={() => {
                      hasUserSelectedModeRef.current = true;
                      explicitExactAssetIdRef.current = null;
                      setSelectedMode("quantized");
                    }}
                    className="ts-checkbox mt-1 h-4 w-4"
                  />
                  <div className="space-y-0.5 text-sm">
                    <span className="block font-medium text-ink">
                      Palette reduction / quantization
                    </span>
                    <span className="block text-xs text-muted">
                      Reduces gradients or noisy scans deterministically (
                      {config.min_target_colours}–{config.max_target_colours} colours). Source file
                      stays untouched.
                    </span>
                  </div>
                </label>
              </div>

              {!hasActiveExactFailureBanner &&
                analysisState.exceeds_exact_limit &&
                analysisState.detected_unique_colours !== null &&
                selectedMode === "exact" && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-status-infoBorder bg-status-infoBg px-3.5 py-2.5 text-xs text-status-infoText">
                    <div className="flex items-start gap-2">
                      <InfoIcon className="mt-0.5 h-4 w-4 shrink-0" />
                      <p>
                        <strong>
                          {analysisState.detected_unique_colours.toLocaleString()} distinct colours
                        </strong>{" "}
                        detected in this artwork, which exceeds the {config.max_exact_colours}
                        -colour Exact limit. Select Palette reduction / quantization to continue.
                      </p>
                    </div>
                    {canAnalyze && !isRunActive && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          hasUserSelectedModeRef.current = true;
                          setSelectedMode("quantized");
                        }}
                      >
                        Select Quantized Mode
                      </Button>
                    )}
                  </div>
                )}

              {analysisState.exceeds_exact_limit &&
                analysisState.detected_unique_colours !== null &&
                selectedMode === "quantized" && (
                  <div className="flex items-start gap-2 rounded-md border border-status-infoBorder bg-status-infoBg px-3.5 py-2.5 text-xs text-status-infoText">
                    <InfoIcon className="mt-0.5 h-4 w-4 shrink-0" />
                    <p>
                      <strong>
                        {analysisState.detected_unique_colours.toLocaleString()} distinct colours
                      </strong>{" "}
                      detected in this artwork — Quantized palette reduction is selected because
                      Exact extraction supports at most {config.max_exact_colours} unique colours.
                    </p>
                  </div>
                )}

              {selectedMode === "quantized" && (
                <div className="space-y-3 rounded-md border border-status-warningBorder bg-status-warningBg px-3.5 py-3">
                  <div className="flex items-start gap-2.5 text-xs text-status-warningText">
                    <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                    <p>
                      <strong>Appearance change notice:</strong> Quantization groups near-colours
                      into a smaller palette, which alters visual appearance relative to raw source
                      pixels. Review every swatch before confirming.
                    </p>
                  </div>

                  <div className="grid gap-3 md:grid-cols-2">
                    <div className="space-y-1">
                      <label
                        htmlFor={strategySelectId}
                        className="block text-xs font-medium text-ink"
                      >
                        Extraction strategy
                      </label>
                      <select
                        id={strategySelectId}
                        value={extractionStrategy}
                        disabled={!canAnalyze || isRunActive}
                        onChange={(e) =>
                          setExtractionStrategy(e.target.value as ExtractionStrategy)
                        }
                        className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2 text-xs text-ink"
                      >
                        <option value="auto">Auto (Spot Graphic vs Photo)</option>
                        <option value="spot_graphic">
                          Flat Graphic / Screen Print (Anti-Alias Resistant)
                        </option>
                        <option value="photographic">
                          Continuous Photo / Gradient (SLIC + Chroma)
                        </option>
                      </select>
                    </div>

                    <div className="flex items-end">
                      <Checkbox
                        label="Auto-detect optimal ink count"
                        description="Finds every ink the design needs (incl. thin outlines and accent dots) and drops anti-aliasing blends."
                        checked={autoColourCount}
                        disabled={!canAnalyze || isRunActive || submittingRun}
                        onChange={(e) => setAutoColourCount(e.target.checked)}
                      />
                    </div>
                  </div>

                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <label htmlFor={targetSliderId} className="text-xs font-medium text-ink">
                        Target palette size
                      </label>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {[4, 6, 8, 12, 16].map((preset) => (
                          <button
                            key={preset}
                            type="button"
                            disabled={!canAnalyze || isRunActive}
                            onClick={() => {
                              setAutoColourCount(false);
                              setTargetColours(preset);
                            }}
                            className={cn(
                              "min-h-[44px] min-w-[44px] rounded border px-2 text-xs font-medium transition-colors",
                              !autoColourCount && targetColours === preset
                                ? "border-accent bg-accent-solid text-white"
                                : "border-border bg-surface text-ink hover:border-accent-text hover:bg-subtle"
                            )}
                          >
                            {preset}
                          </button>
                        ))}
                        <Badge variant="accent" monospace>
                          {autoColourCount ? "Auto inks" : `${targetColours} colours`}
                        </Badge>
                      </div>
                    </div>
                    <input
                      id={targetSliderId}
                      type="range"
                      min={config.min_target_colours}
                      max={config.max_target_colours}
                      step={1}
                      value={targetColours}
                      aria-valuetext={`${targetColours} target colours`}
                      disabled={!canAnalyze || isRunActive || autoColourCount}
                      style={sliderStyle}
                      onChange={(e) => {
                        setAutoColourCount(false);
                        setTargetColours(Number(e.target.value));
                      }}
                      className="ts-range"
                    />
                  </div>
                </div>
              )}

              <div className="grid gap-3 md:grid-cols-2">
                <Checkbox
                  label="Ignore transparent background pixels"
                  description={`Exclude transparent & fringe pixels (alpha < ${config.alpha_threshold}) from coverage.`}
                  checked={ignoreTransparent}
                  disabled={!canAnalyze || isRunActive || submittingRun}
                  onChange={(e) => setIgnoreTransparent(e.target.checked)}
                />

                <Checkbox
                  label="Isolate subject / ignore studio backdrop"
                  description="Exclude border-connected walls or backdrops without affecting enclosed garment highlights."
                  checked={ignoreBorderBackground}
                  disabled={!canAnalyze || isRunActive || submittingRun}
                  onChange={(e) => setIgnoreBorderBackground(e.target.checked)}
                />

                {selectedMode === "quantized" && (
                  <Checkbox
                    label="Keep locked swatches from latest palette"
                    description="Pinned HEX colours stay fixed while remaining clusters quantize."
                    checked={respectLocked}
                    disabled={!canAnalyze || isRunActive || submittingRun}
                    onChange={(e) => setRespectLocked(e.target.checked)}
                  />
                )}
              </div>

              <Input
                label="Palette name (optional)"
                placeholder="e.g. Base Screen Palette"
                maxLength={128}
                value={customPaletteName}
                disabled={!canAnalyze || isRunActive || submittingRun}
                onChange={(e) => setCustomPaletteName(e.target.value)}
              />

              {runSubmitError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-md border border-status-dangerBorder bg-status-dangerBg px-3 py-2 text-xs text-status-dangerText"
                >
                  <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{runSubmitError}</span>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                <p className="text-xs text-muted">
                  Deterministic analysis preserves immutable source{" "}
                  <span className="font-mono">
                    {job.source_asset.checksum_sha256.slice(0, 12)}…
                  </span>
                </p>

                {canAnalyze ? (
                  <Button
                    type="button"
                    variant="primary"
                    size="sm"
                    loading={submittingRun}
                    disabled={isRunActive || submittingRun || retryingRun}
                    leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
                    onClick={() => void handleStartAnalysis()}
                  >
                    {activePalette
                      ? selectedMode === "quantized"
                        ? autoColourCount
                          ? "Re-run Colour Analysis (Quantized · Auto)"
                          : `Re-run Colour Analysis (Quantized · ${targetColours})`
                        : "Re-run Colour Analysis (Exact)"
                      : selectedMode === "quantized"
                        ? autoColourCount
                          ? "Run Colour Analysis (Quantized · Auto)"
                          : `Run Colour Analysis (Quantized · ${targetColours})`
                        : "Run Colour Analysis (Exact)"}
                  </Button>
                ) : (
                  <Badge variant="neutral">Read-only role</Badge>
                )}
              </div>
            </fieldset>

            {/* Task lifecycle banner (queued / running / failed) */}
            {latestRun && (latestRun.status === "queued" || latestRun.status === "running") && (
              <div className="space-y-2 rounded-md border border-status-infoBorder bg-status-infoBg p-3.5">
                <div className="flex items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2 font-medium text-status-infoText">
                    <StatusMark
                      status={latestRun.status === "queued" ? "pending" : "running"}
                      progress={
                        latestRun.status === "running" && latestRun.progress_percent !== null
                          ? latestRun.progress_percent / 100
                          : undefined
                      }
                      size={16}
                    />
                    <Badge variant={getRunStatusBadge(latestRun.status).variant} dot>
                      {getRunStatusBadge(latestRun.status).label}
                    </Badge>
                    <span className="capitalize">{formatStageLabel(latestRun.progress_stage)}</span>
                  </div>
                  <span className="font-mono text-status-infoText">
                    {latestRun.progress_percent ?? 0}%
                  </span>
                </div>
                <progress
                  className="ts-progress"
                  aria-label="Colour analysis progress"
                  max={100}
                  value={
                    latestRun.status === "running" ? (latestRun.progress_percent ?? 25) : undefined
                  }
                />
              </div>
            )}

            {latestRun &&
              latestRun.status === "failed" &&
              !(
                latestRun.error_code === "EXACT_COLOUR_LIMIT_EXCEEDED" &&
                latestRun.source_asset_id &&
                latestRun.source_asset_id !== job.source_asset.id
              ) && (
                <div
                  role="alert"
                  className="space-y-2.5 rounded-md border border-status-dangerBorder bg-status-dangerBg p-3.5"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex items-start gap-2 text-sm text-status-dangerText">
                      <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                      <div>
                        <p className="font-medium">
                          Analysis failed {latestRun.error_code ? `(${latestRun.error_code})` : ""}
                        </p>
                        <p className="mt-0.5 text-xs">
                          {latestRun.error_message ?? "The image analysis run did not complete."}
                        </p>
                      </div>
                    </div>
                    {canAnalyze && (
                      <div className="flex flex-wrap items-center gap-2">
                        {latestRun.error_code === "EXACT_COLOUR_LIMIT_EXCEEDED" && (
                          <Button
                            type="button"
                            variant="primary"
                            size="sm"
                            loading={submittingRun}
                            disabled={isRunActive || submittingRun || retryingRun}
                            onClick={() => {
                              void handleStartAnalysis("quantized", 12);
                            }}
                          >
                            Run Quantized (12 colours)
                          </Button>
                        )}
                        {!(
                          latestRun.error_code === "EXACT_COLOUR_LIMIT_EXCEEDED" &&
                          analysisState.exceeds_exact_limit
                        ) && (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            loading={retryingRun}
                            disabled={isRunActive || submittingRun || retryingRun}
                            leftIcon={<RefreshIcon className="h-3.5 w-3.5" />}
                            onClick={() => void handleRetryFailedRun(latestRun.id)}
                          >
                            Retry Failed Run
                          </Button>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}

            {/* Interactive Plate & Pixel Colour Inspector */}
            <PlateInspector
              organizationId={organizationId}
              jobId={job.id}
              sourceAsset={job.source_asset}
              activePalette={activePalette}
              inspectedEntryId={inspectedEntryId}
              canEditPalette={canAnalyze}
              onPinColourToPalette={handlePinColourToPalette}
              onIncreaseTargetColours={
                canAnalyze
                  ? (nextCount) => {
                      void handleStartAnalysis("quantized", nextCount);
                    }
                  : undefined
              }
              onSelectEntryForPlate={(entryId) =>
                setInspectedEntryId((prev) => (prev === entryId ? null : entryId))
              }
            />

            {/* Extracted Palette Workspace */}
            {activePalette ? (
              <div className="space-y-4 border-t border-border-subtle pt-4">
                {/* Honest production-ink disclaimer */}
                <div className="flex items-start gap-2 rounded-md border border-status-infoBorder bg-status-infoBg px-3 py-2 text-xs text-status-infoText">
                  <InfoIcon className="mt-0.5 h-4 w-4 shrink-0" />
                  <p>
                    Extracted HEX and RGB swatches reflect image pixel values and coverage only.
                    They do not claim certified print inks or spot Pantone matches.
                  </p>
                </div>

                {/* Palette controls & provenance summary */}
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    {renamingPalette ? (
                      <div className="flex flex-wrap items-center gap-2">
                        <Input
                          label="Rename palette"
                          hideLabel
                          value={paletteNameDraft}
                          maxLength={128}
                          disabled={savingPaletteMeta}
                          onChange={(e) => setPaletteNameDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              if (isImeConfirmingEnter(e)) {
                                return;
                              }
                              void handleSavePaletteName();
                            } else if (e.key === "Escape") {
                              setRenamingPalette(false);
                            }
                          }}
                          wrapperClassName="w-60"
                        />
                        <Button
                          type="button"
                          variant="primary"
                          size="sm"
                          loading={savingPaletteMeta}
                          onClick={() => void handleSavePaletteName()}
                        >
                          Save
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => setRenamingPalette(false)}
                        >
                          Cancel
                        </Button>
                      </div>
                    ) : (
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-base font-semibold text-ink">{activePalette.name}</h3>
                        {canAnalyze && (
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            aria-label="Rename palette"
                            leftIcon={<EditIcon className="h-3.5 w-3.5" />}
                            onClick={() => {
                              setPaletteNameDraft(activePalette.name);
                              setRenamingPalette(true);
                            }}
                          >
                            Rename
                          </Button>
                        )}
                      </div>
                    )}

                    <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                      <div>
                        <dt className="inline">Mode: </dt>
                        <dd className="inline font-medium text-ink">
                          {activePalette.analysis_mode === "quantized"
                            ? `Quantized (target ${activePalette.target_colour_count ?? activePalette.entries.length})`
                            : "Exact extraction"}
                        </dd>
                      </div>
                      <div>
                        <dt className="inline">Unique pixels colours: </dt>
                        <dd className="inline font-mono text-ink">
                          {activePalette.unique_colour_count.toLocaleString()}
                        </dd>
                      </div>
                      <div>
                        <dt className="inline">Analyzed: </dt>
                        <dd className="inline font-mono text-ink">
                          {activePalette.analyzed_pixels.toLocaleString()} /{" "}
                          {activePalette.total_pixels.toLocaleString()} px
                        </dd>
                      </div>
                      <div>
                        <dt className="inline">Algorithm: </dt>
                        <dd className="inline font-mono text-ink">
                          {activePalette.algorithm_name} v{activePalette.algorithm_version}
                        </dd>
                      </div>
                    </dl>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {analysisState.palettes.length > 1 && (
                      <div className="flex items-center gap-1.5">
                        <label htmlFor={paletteSelectId} className="text-xs text-muted">
                          History:
                        </label>
                        <select
                          id={paletteSelectId}
                          value={activePalette.id}
                          onChange={(e) => {
                            setSelectedPaletteId(e.target.value);
                            setInspectedEntryId(null);
                            setMergeSelectedIds([]);
                            setEditingEntryId(null);
                          }}
                          className="ts-select min-h-[44px] rounded-md border border-border bg-surface px-2.5 text-xs text-ink"
                        >
                          {analysisState.palettes.map((pal) => (
                            <option key={pal.id} value={pal.id}>
                              {pal.name} ({pal.entries.length})
                            </option>
                          ))}
                        </select>
                      </div>
                    )}

                    {canAnalyze && (
                      <>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={mergeSelectedIds.length < 2}
                          onClick={openMergeDialog}
                        >
                          Merge Selected ({mergeSelectedIds.length})
                        </Button>
                        <Button
                          type="button"
                          variant={activePalette.is_confirmed ? "outline" : "primary"}
                          size="sm"
                          loading={savingPaletteMeta}
                          leftIcon={<CheckCircleIcon className="h-3.5 w-3.5" />}
                          onClick={() => void handleToggleConfirmPalette()}
                        >
                          {activePalette.is_confirmed ? "Reopen Palette" : "Confirm Palette"}
                        </Button>
                      </>
                    )}
                  </div>
                </div>

                {(activePalette.quality_status === "warning" ||
                  activePalette.quality_status === "failed" ||
                  (activePalette.quality_warnings &&
                    activePalette.quality_warnings.length > 0)) && (
                  <div
                    role="status"
                    className={cn(
                      "flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs",
                      activePalette.quality_status === "failed"
                        ? "border-status-dangerBorder bg-status-dangerBg text-status-dangerText"
                        : "border-status-warningBorder bg-status-warningBg text-status-warningText"
                    )}
                  >
                    <div className="flex items-start gap-2">
                      <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
                      <div className="space-y-0.5">
                        <p className="font-medium">
                          {activePalette.quality_warnings &&
                          activePalette.quality_warnings.length > 0
                            ? activePalette.quality_warnings[0]
                            : "Palette fidelity warning detected."}
                        </p>
                        {typeof activePalette.coverage_within_tolerance_percent === "number" && (
                          <p className="text-[11px] opacity-90">
                            Within tolerance:{" "}
                            {activePalette.coverage_within_tolerance_percent.toFixed(1)}%
                            {typeof activePalette.p95_delta_e === "number"
                              ? ` · 95th pct ΔE00 ${activePalette.p95_delta_e.toFixed(1)}`
                              : ""}
                          </p>
                        )}
                      </div>
                    </div>
                    {canAnalyze && activePalette.recommended_target_colours && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="min-h-[44px] shrink-0 bg-surface text-ink"
                        loading={submittingRun}
                        onClick={() =>
                          void handleStartAnalysis(
                            "quantized",
                            activePalette.recommended_target_colours!
                          )
                        }
                      >
                        Increase to {activePalette.recommended_target_colours} plates
                      </Button>
                    )}
                  </div>
                )}

                {/* Ordered Swatch Rows */}
                <ul className="divide-y divide-border-subtle rounded-md border border-border-subtle bg-surface">
                  {activePalette.entries.map((entry, idx) => {
                    const isEditing = editingEntryId === entry.id;
                    const isBusy = busyEntryId === entry.id;
                    const isMergeChecked = mergeSelectedIds.includes(entry.id);
                    const isInspectingPlate = inspectedEntryId === entry.id;
                    const canDeleteEntry =
                      canAnalyze && !entry.is_locked && activePalette.entries.length > 1;

                    return (
                      <li
                        key={entry.id}
                        className={cn(
                          "p-3 transition-colors",
                          isInspectingPlate && "bg-subtle/80 ring-1 ring-inset ring-accent"
                        )}
                      >
                        <div className="flex flex-wrap items-center gap-3">
                          {canAnalyze && (
                            <input
                              type="checkbox"
                              checked={isMergeChecked}
                              aria-label={`Select ${entry.display_name} for merge`}
                              data-tip="Tick two or more inks, then merge them into one screen."
                              onChange={() => toggleMergeCheckbox(entry.id)}
                              className="ts-checkbox h-4 w-4 shrink-0"
                            />
                          )}

                          <span
                            data-colour-swatch="true"
                            aria-label={`Swatch colour ${entry.hex_value}`}
                            className="ts-colour-swatch h-9 w-9 shrink-0 rounded border border-border-strong shadow-sm"
                            style={{ backgroundColor: entry.hex_value }}
                          />

                          <div className="min-w-[180px] flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-xs text-muted">
                                {entry.entry_key}
                              </span>
                              <span className="font-medium text-ink">{entry.display_name}</span>
                              {entry.hue_family && (
                                <Badge variant="neutral">{entry.hue_family}</Badge>
                              )}
                              <Badge variant="neutral">
                                {entry.origin_mode === "quantized" ? "Quantized" : "Exact"}
                              </Badge>
                              {entry.is_locked && <Badge variant="warning">Locked</Badge>}
                              {!entry.is_selected && <Badge variant="neutral">Excluded</Badge>}
                            </div>

                            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-muted">
                              <span className="font-mono text-ink">{entry.hex_value}</span>
                              <span className="font-mono">
                                rgb({entry.rgb_r}, {entry.rgb_g}, {entry.rgb_b})
                              </span>
                              {entry.cmyk && entry.cmyk.length === 4 && (
                                <span className="font-mono">cmyk({entry.cmyk.join(", ")}%)</span>
                              )}
                              {entry.lab_l !== null &&
                                entry.lab_l !== undefined &&
                                entry.lab_a !== null &&
                                entry.lab_a !== undefined &&
                                entry.lab_b !== null &&
                                entry.lab_b !== undefined && (
                                  <span className="font-mono">
                                    L*a*b* ({entry.lab_l.toFixed(0)}, {entry.lab_a.toFixed(0)},{" "}
                                    {entry.lab_b.toFixed(0)})
                                  </span>
                                )}
                              <span>{entry.pixel_count.toLocaleString()} px</span>
                              <span className="font-medium text-ink">
                                {entry.coverage_percent.toFixed(2)}%
                              </span>
                              {entry.reference_code && (
                                <span className="font-mono text-[11px] text-muted">
                                  Ref: {entry.reference_code} (ΔE{" "}
                                  {entry.reference_delta_e?.toFixed(1) ?? "—"})
                                </span>
                              )}
                            </div>

                            {/* Coverage meter bar */}
                            <div
                              aria-hidden="true"
                              className="mt-1.5 h-1.5 w-full max-w-xs overflow-hidden rounded-full bg-subtle"
                            >
                              <div
                                className="h-full rounded-full bg-accent transition-all"
                                style={{
                                  width: `${Math.min(100, Math.max(entry.coverage_percent > 0 ? 2 : 0, entry.coverage_percent))}%`,
                                }}
                              />
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-1.5">
                            <Button
                              type="button"
                              variant={isInspectingPlate ? "primary" : "outline"}
                              size="sm"
                              aria-pressed={isInspectingPlate}
                              onClick={() =>
                                setInspectedEntryId((prev) => (prev === entry.id ? null : entry.id))
                              }
                            >
                              {isInspectingPlate ? "Hide Plate" : "Inspect Plate"}
                            </Button>

                            {canAnalyze && (
                              <>
                                <Button
                                  type="button"
                                  variant={entry.is_selected ? "outline" : "ghost"}
                                  size="sm"
                                  disabled={isBusy}
                                  onClick={() =>
                                    void handlePatchEntryFlags(entry, {
                                      is_selected: !entry.is_selected,
                                    })
                                  }
                                >
                                  {entry.is_selected ? "Included" : "Excluded"}
                                </Button>

                                <Button
                                  type="button"
                                  variant={entry.is_locked ? "outline" : "ghost"}
                                  size="sm"
                                  disabled={isBusy}
                                  onClick={() =>
                                    void handlePatchEntryFlags(entry, {
                                      is_locked: !entry.is_locked,
                                    })
                                  }
                                >
                                  {entry.is_locked ? "Unlock" : "Lock"}
                                </Button>

                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="sm"
                                  aria-label={`Move ${entry.display_name} up`}
                                  disabled={isBusy || idx === 0}
                                  onClick={() => void handleMoveEntry(idx, -1)}
                                >
                                  Up
                                </Button>
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="sm"
                                  aria-label={`Move ${entry.display_name} down`}
                                  disabled={isBusy || idx === activePalette.entries.length - 1}
                                  onClick={() => void handleMoveEntry(idx, 1)}
                                >
                                  Down
                                </Button>

                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="sm"
                                  disabled={isBusy}
                                  leftIcon={<EditIcon className="h-3.5 w-3.5" />}
                                  onClick={() =>
                                    isEditing ? setEditingEntryId(null) : startEditingEntry(entry)
                                  }
                                >
                                  Edit
                                </Button>

                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="sm"
                                  aria-label={`Remove ${entry.display_name}`}
                                  data-tip={`Remove ${entry.display_name}. Its areas go to the nearest remaining ink when you separate.`}
                                  disabled={!canDeleteEntry || isBusy}
                                  onClick={() => setRemoveCandidate(entry)}
                                >
                                  <TrashIcon className="h-3.5 w-3.5" />
                                </Button>
                              </>
                            )}
                          </div>
                        </div>

                        {isEditing && canAnalyze && (
                          <div className="mt-3 rounded-md border border-border-subtle bg-subtle/50 p-3">
                            <div className="grid gap-3 sm:grid-cols-2">
                              <Input
                                label="Swatch display name"
                                value={entryNameDraft}
                                maxLength={128}
                                onChange={(e) => setEntryNameDraft(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    e.preventDefault();
                                    if (isImeConfirmingEnter(e)) {
                                      return;
                                    }
                                    void handleSaveEntryEdit(entry);
                                  }
                                }}
                              />
                              <div className="space-y-1">
                                <div className="flex items-end gap-2">
                                  <div className="flex flex-col gap-1">
                                    <label
                                      htmlFor={`picker-${entry.id}`}
                                      className="block text-sm font-medium text-ink"
                                    >
                                      Colour
                                    </label>
                                    <input
                                      id={`picker-${entry.id}`}
                                      type="color"
                                      aria-label={`Pick colour for ${entry.display_name}`}
                                      value={
                                        /^#[0-9a-fA-F]{6}$/.test(entryHexDraft.trim())
                                          ? entryHexDraft.trim()
                                          : entry.hex_value
                                      }
                                      disabled={entry.is_locked}
                                      onChange={(e) =>
                                        setEntryHexDraft(e.target.value.toUpperCase())
                                      }
                                      className="h-[44px] w-12 cursor-pointer rounded border border-border bg-surface p-1 disabled:cursor-not-allowed disabled:opacity-50"
                                    />
                                  </div>
                                  <Input
                                    label="HEX colour value"
                                    monospace
                                    maxLength={7}
                                    value={entryHexDraft}
                                    disabled={entry.is_locked}
                                    wrapperClassName="flex-1"
                                    onChange={(e) => setEntryHexDraft(e.target.value)}
                                    onKeyDown={(e) => {
                                      if (e.key === "Enter") {
                                        e.preventDefault();
                                        if (isImeConfirmingEnter(e)) {
                                          return;
                                        }
                                        void handleSaveEntryEdit(entry);
                                      }
                                    }}
                                  />
                                </div>
                                <p className="text-xs text-muted">
                                  {entry.is_locked
                                    ? "Unlock swatch first to edit its HEX/RGB colour."
                                    : (hexToRgbString(entryHexDraft) ??
                                      "Enter a valid #RRGGBB HEX value.")}
                                </p>
                              </div>
                            </div>

                            {entryEditError && (
                              <p
                                role="alert"
                                className="mt-2 text-xs font-medium text-status-dangerText"
                              >
                                {entryEditError}
                              </p>
                            )}

                            <div className="mt-3 flex justify-end gap-2">
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={() => setEditingEntryId(null)}
                              >
                                Cancel
                              </Button>
                              <Button
                                type="button"
                                variant="primary"
                                size="sm"
                                loading={isBusy}
                                onClick={() => void handleSaveEntryEdit(entry)}
                              >
                                Save Swatch
                              </Button>
                            </div>
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>

                {activePalette.confirmed_at && (
                  <p className="text-xs text-muted">
                    Confirmed {formatTimestamp(activePalette.confirmed_at)}
                  </p>
                )}
              </div>
            ) : (
              (!latestRun || latestRun.status === "succeeded") && (
                <EmptyState
                  title="No colour palette extracted yet"
                  description="Choose Exact colour extraction or Palette reduction above, then click Run Colour Analysis."
                />
              )
            )}
          </>
        )}
      </CardContent>

      {/* Merge confirmation dialog */}
      <ConfirmDialog
        open={mergeDialogOpen}
        onCancel={() => setMergeDialogOpen(false)}
        onConfirm={() => void handleConfirmMerge()}
        loading={merging}
        tone="primary"
        title={`Merge ${mergeCandidates.length} palette swatches?`}
        description={
          <div className="space-y-3">
            <p>
              Combining swatches adds their pixel counts and coverage percentages into the kept
              target swatch and removes the merged entries. Source artwork stays untouched.
            </p>
            <div className="space-y-1">
              <label htmlFor="merge-target-select" className="block text-xs font-medium text-ink">
                Target swatch colour to keep
              </label>
              <select
                id="merge-target-select"
                value={mergeTargetId}
                onChange={(e) => setMergeTargetId(e.target.value)}
                className="ts-select min-h-[44px] w-full rounded-md border border-border bg-surface px-2.5 text-sm text-ink"
              >
                {mergeCandidates.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.display_name} ({item.hex_value} — {item.coverage_percent.toFixed(1)}%)
                  </option>
                ))}
              </select>
            </div>
            <Input
              label="Merged swatch name"
              value={mergeNameDraft}
              maxLength={128}
              onChange={(e) => setMergeNameDraft(e.target.value)}
            />
          </div>
        }
        confirmLabel="Confirm Merge"
      />

      {/* Remove swatch confirmation dialog */}
      <ConfirmDialog
        open={removeCandidate !== null}
        onCancel={() => setRemoveCandidate(null)}
        onConfirm={() => void handleConfirmRemove()}
        loading={removing}
        tone="danger"
        title="Remove palette swatch?"
        description={
          removeCandidate
            ? `Remove "${removeCandidate.display_name}" (${removeCandidate.hex_value}, ${removeCandidate.coverage_percent.toFixed(2)}%) from this palette? You can re-run analysis anytime from the preserved source.`
            : ""
        }
        confirmLabel="Remove Swatch"
      />
    </Card>
  );
}
