"use client";

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog } from "@/components/ui/dialog";
import {
  AlertCircleIcon,
  AlertTriangleIcon,
  CheckCircleIcon,
  InfoIcon,
} from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import {
  centerCanvasInViewport,
  clampNumber,
  computeFitZoom,
  screenToImagePoint,
  simplifyStrokePoints,
  zoomAroundPoint,
} from "@/features/projects/canvas-utils";
import { formatTimestamp } from "@/features/projects/formatters";
import { cn } from "@/lib/cn";
import {
  ApiClientError,
  applyPlateEdit,
  discardSeparationDraft,
  fetchAuthorizedAssetBlobUrl,
  getAssetPreviewUrl,
  getSeparationCompositeUrl,
  getSeparationEditHistory,
  getSeparationPlateMaskUrl,
  previewPlateMorphology,
  redoPlateEdit,
  saveSeparationRevision,
  selectPlateConnectedRegion,
  undoPlateEdit,
  updateSeparationPlate,
} from "@/services/api-client";
import type {
  EditHistoryState,
  JobDetail,
  JobSeparationState,
  MorphologyPreviewResponse,
  SelectRegionResponse,
  SeparationPlateItem,
  SeparationSetDetail,
} from "@/types/api";

export type ViewerLayout = "composite" | "plate_tinted" | "plate_mask" | "split" | "overlay";
export type BackdropStyle = "checker" | "ivory" | "obsidian";
export type EditorTool = "select" | "pan" | "brush" | "erase" | "fill";

const TOOL_LABELS: Record<EditorTool, string> = {
  select: "Inspect / Select Region",
  pan: "Pan / Hand",
  brush: "Brush",
  erase: "Eraser",
  fill: "Flood Fill",
};

const KEYBOARD_SHORTCUTS: readonly { keys: string; action: string }[] = [
  { keys: "V", action: "Inspect / Select connected region tool" },
  { keys: "H / Space + Drag", action: "Pan canvas" },
  { keys: "B", action: "Brush tool (paint mask pixels)" },
  { keys: "E", action: "Eraser tool (clear mask pixels)" },
  { keys: "G", action: "Flood Fill tool" },
  { keys: "[ / ]", action: "Decrease / increase brush size" },
  { keys: "+ / - (or Wheel)", action: "Zoom in / zoom out around cursor" },
  { keys: "0", action: "Fit artwork to screen" },
  { keys: "1", action: "Actual size (100%)" },
  { keys: "Ctrl+Z / Cmd+Z", action: "Undo last confirmed edit" },
  { keys: "Ctrl+Y / Ctrl+Shift+Z", action: "Redo undone edit" },
  { keys: "Ctrl+S / Cmd+S", action: "Save edits as preserved revision" },
  { keys: "?", action: "Open keyboard shortcuts reference" },
];

function safeRevoke(url: string | null) {
  if (url && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
    URL.revokeObjectURL(url);
  }
}

function getBackdropClasses(backdrop: BackdropStyle): string {
  if (backdrop === "ivory") {
    return "bg-[#FAF9F5] text-slate-900";
  }
  if (backdrop === "obsidian") {
    return "bg-slate-900 text-slate-100";
  }
  return "ts-checkerboard";
}

function getOperationSummary(op: EditHistoryState["operations"][number]): string {
  const rawSummary = op.parameters_json?.["_summary"];
  if (typeof rawSummary === "string" && rawSummary.trim()) {
    return rawSummary;
  }
  return op.operation_type.replaceAll("_", " ");
}

export interface PlateEditorWorkspaceProps {
  organizationId: string;
  job: JobDetail;
  sepState: JobSeparationState;
  activeSet: SeparationSetDetail;
  canEditPlates: boolean;
  onActiveSetUpdated: (nextSet: SeparationSetDetail) => void;
  onSelectRevisionSet: (sepSetId: string) => Promise<void>;
  onSeparationStateReplaced: (nextState: JobSeparationState) => void;
  onDirtyChange?: (dirty: boolean) => void;
  onActivityRefresh?: () => void;
  onStatusAnnouncement?: (message: string) => void;
}

/**
 * Phase 9 Three-Column Separation Plate Viewer & Editor (`SRS FR-EDIT-001..015`, `TAD §7.4–8.4`).
 */
export function PlateEditorWorkspace({
  organizationId,
  job,
  sepState,
  activeSet,
  canEditPlates,
  onActiveSetUpdated,
  onSelectRevisionSet,
  onSeparationStateReplaced,
  onDirtyChange,
  onActivityRefresh,
  onStatusAnnouncement,
}: PlateEditorWorkspaceProps) {
  const toast = useToast();
  const rootRef = useRef<HTMLDivElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const strokeCanvasRef = useRef<HTMLCanvasElement>(null);

  const revisionSelectId = useId();
  const backdropSelectId = useId();
  const brushSizeSliderId = useId();
  const overlaySliderId = useId();
  const fillModeSelectId = useId();
  const connectivitySelectId = useId();
  const reassignTargetId = useId();
  const mergeTargetId = useId();
  const splitModeId = useId();
  const splitNameId = useId();
  const splitHexId = useId();
  const morphOpId = useId();
  const morphRadiusId = useId();
  const canvasHelpId = useId();

  // Viewport geometry & unified coordinate transform (origin 0,0 across all layers)
  const [viewportSize, setViewportSize] = useState<{ w: number; h: number }>({ w: 680, h: 420 });
  const [zoom, setZoom] = useState<number>(1);
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [expandedWorkspace, setExpandedWorkspace] = useState(false);

  // Active plate & visibility separation (FR-EDIT-009: independent state)
  const [selectedPlateId, setSelectedPlateId] = useState<string | null>(
    activeSet.plates[0]?.id ?? null
  );
  const [updatingPlateId, setUpdatingPlateId] = useState<string | null>(null);

  // View & display options
  const [viewerLayout, setViewerLayout] = useState<ViewerLayout>("split");
  const [backdrop, setBackdrop] = useState<BackdropStyle>("checker");
  const [sourceOverlayOpacity, setSourceOverlayOpacity] = useState<number>(35);

  // Authoritative history & save/pending status
  const [editHistory, setEditHistory] = useState<EditHistoryState | null>(null);
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [saveFailedMessage, setSaveFailedMessage] = useState<string | null>(null);
  const [editError, setEditError] = useState<string | null>(null);

  // Tool settings
  const [activeTool, setActiveTool] = useState<EditorTool>("select");
  const maxBrushSize = sepState.config.max_brush_size_px ?? 128;
  const maxMorphRadius = sepState.config.max_morph_radius_px ?? 5;
  const [brushSize, setBrushSize] = useState<number>(8);
  const [fillMode, setFillMode] = useState<"add" | "erase">("add");
  const [connectivity, setConnectivity] = useState<4 | 8>(8);
  const [hoverPoint, setHoverPoint] = useState<{ x: number; y: number; inBounds: boolean } | null>(
    null
  );
  const [spacePressed, setSpacePressed] = useState(false);

  // Connected-region selection state
  const [selection, setSelection] = useState<SelectRegionResponse | null>(null);
  const [selectionOverlayUrl, setSelectionOverlayUrl] = useState<string | null>(null);
  const [reassignTargetPlateId, setReassignTargetPlateId] = useState<string>("");

  // Swatch/Rename inspector draft fields
  const [swatchName, setSwatchName] = useState("");
  const [swatchHex, setSwatchHex] = useState("#18366F");
  const [swatchCode, setSwatchCode] = useState("");
  const [swatchNotes, setSwatchNotes] = useState("");

  // Structural merge / split / morphology fields
  const [mergeTargetPlateId, setMergeTargetPlateId] = useState<string>("");
  const [splitMode, setSplitMode] = useState<"region" | "stray_islands">("stray_islands");
  const [splitNewName, setSplitNewName] = useState("");
  const [splitNewHex, setSplitNewHex] = useState("#B89A58");
  const [morphOp, setMorphOp] = useState<"dilate" | "erode" | "open" | "close">("dilate");
  const [morphRadius, setMorphRadius] = useState<number>(1);
  const [morphPreview, setMorphPreview] = useState<MorphologyPreviewResponse | null>(null);

  // Dialog states
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [saveModalOpen, setSaveModalOpen] = useState(false);
  const [saveNotes, setSaveNotes] = useState("");
  const [mergeConfirmOpen, setMergeConfirmOpen] = useState(false);
  const [splitConfirmOpen, setSplitConfirmOpen] = useState(false);
  const [discardConfirmOpen, setDiscardConfirmOpen] = useState(false);
  const [pendingRevisionSwitchId, setPendingRevisionSwitchId] = useState<string | null>(null);

  // Loaded authorized binary blobs
  const [compositeBlobUrl, setCompositeBlobUrl] = useState<string | null>(null);
  const [plateMaskBlobUrl, setPlateMaskBlobUrl] = useState<string | null>(null);
  const [plateTintedBlobUrl, setPlateTintedBlobUrl] = useState<string | null>(null);
  const [sourceBlobUrl, setSourceBlobUrl] = useState<string | null>(null);
  const [loadingImages, setLoadingImages] = useState(false);

  // Live pointer drag & stroke refs (zero extra renders per mousemove pixel)
  const panDragRef = useRef<{
    active: boolean;
    startClientX: number;
    startClientY: number;
    origPanX: number;
    origPanY: number;
  } | null>(null);
  const strokeRef = useRef<{
    active: boolean;
    tool: "brush" | "erase";
    points: [number, number][];
    lastPreviewPt: [number, number] | null;
  } | null>(null);

  const activePlate: SeparationPlateItem | null = useMemo(() => {
    if (activeSet.plates.length === 0) {
      return null;
    }
    return activeSet.plates.find((p) => p.id === selectedPlateId) ?? activeSet.plates[0] ?? null;
  }, [activeSet.plates, selectedPlateId]);

  const otherPlates = useMemo(
    () => activeSet.plates.filter((p) => p.id !== activePlate?.id),
    [activePlate?.id, activeSet.plates]
  );

  const hasUnsavedEdits = editHistory?.has_unsaved_edits ?? Boolean(activeSet.has_unsaved_edits);
  const unsavedEditCount = editHistory?.unsaved_edit_count ?? activeSet.unsaved_edit_count ?? 0;
  const isWorkingDraft = editHistory?.is_working_draft ?? Boolean(activeSet.is_working_draft);
  const canUndo = editHistory?.can_undo ?? Boolean(activeSet.can_undo);
  const canRedo = editHistory?.can_redo ?? Boolean(activeSet.can_redo);
  const isLockedRevision =
    activeSet.revision_status === "approved" ||
    Boolean(sepState.revisions.find((r) => r.id === activeSet.revision_id)?.is_locked);

  // Inform parent & guard browser tab close when unsaved edits exist (#10)
  useEffect(() => {
    onDirtyChange?.(hasUnsavedEdits);
  }, [hasUnsavedEdits, onDirtyChange]);

  useEffect(() => {
    if (!hasUnsavedEdits) {
      return;
    }
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [hasUnsavedEdits]);

  // Measure viewport dimensions cleanly cleanly via ResizeObserver
  useEffect(() => {
    const el = viewportRef.current;
    if (!el || typeof ResizeObserver === "undefined") {
      return;
    }
    const updateSize = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setViewportSize({ w: rect.width, h: rect.height });
      }
    };
    updateSize();
    const ro = new ResizeObserver(updateSize);
    ro.observe(el);
    return () => ro.disconnect();
  }, [expandedWorkspace]);

  // Fit helper centered cleanly at current viewport
  const applyFitZoom = useCallback(
    (w = activeSet.canvas_width, h = activeSet.canvas_height) => {
      const fit = computeFitZoom(viewportSize.w, viewportSize.h, w, h, 20);
      const centered = centerCanvasInViewport(viewportSize.w, viewportSize.h, w, h, fit);
      setZoom(fit);
      setPan({ x: centered.panX, y: centered.panY });
    },
    [activeSet.canvas_height, activeSet.canvas_width, viewportSize.h, viewportSize.w]
  );

  const applyActualSizeZoom = useCallback(() => {
    const centered = centerCanvasInViewport(
      viewportSize.w,
      viewportSize.h,
      activeSet.canvas_width,
      activeSet.canvas_height,
      1
    );
    setZoom(1);
    setPan({ x: centered.panX, y: centered.panY });
  }, [activeSet.canvas_height, activeSet.canvas_width, viewportSize.h, viewportSize.w]);

  // Reset fit view cleanly whenever separation set dimensions change
  useEffect(() => {
    applyFitZoom(activeSet.canvas_width, activeSet.canvas_height);
  }, [activeSet.canvas_height, activeSet.canvas_width, activeSet.id, applyFitZoom]);

  // Keep selected plate valid whenever activeSet changes (e.g. fork creates new plate IDs!)
  useEffect(() => {
    if (activeSet.plates.length === 0) {
      setSelectedPlateId(null);
      return;
    }
    setSelectedPlateId((prev) => {
      if (prev && activeSet.plates.some((p) => p.id === prev)) {
        return prev;
      }
      return activeSet.plates[0]?.id ?? null;
    });
  }, [activeSet.plates]);

  // Sync Swatch inspector & target dropdowns with activePlate
  useEffect(() => {
    if (!activePlate) {
      return;
    }
    setSwatchName(activePlate.name);
    setSwatchHex(activePlate.colour_hex);
    setSwatchCode(String(activePlate.swatch_metadata_json?.["swatch_code"] ?? ""));
    setSwatchNotes(String(activePlate.swatch_metadata_json?.["notes"] ?? ""));
    setSplitNewName(`${activePlate.name} (Split)`);
    setSplitNewHex(activePlate.colour_hex);
    setMorphPreview(null);
  }, [activePlate]);

  useEffect(() => {
    const fallbackId = otherPlates[0]?.id ?? "";
    setReassignTargetPlateId((prev) =>
      otherPlates.some((p) => p.id === prev) ? prev : fallbackId
    );
    setMergeTargetPlateId((prev) => (otherPlates.some((p) => p.id === prev) ? prev : fallbackId));
  }, [otherPlates]);

  // Fetch authoritative operation history when activeSet.id changes
  useEffect(() => {
    let cancelled = false;
    void getSeparationEditHistory(organizationId, job.id, activeSet.id)
      .then((hist) => {
        if (!cancelled) {
          setEditHistory(hist);
        }
      })
      .catch(() => {
        // Gracefully tolerate older mocks lacking /edits
        if (!cancelled) {
          setEditHistory(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeSet.id, activeSet.updated_at, job.id, organizationId]);

  // Clear stale selection whenever set or active plate changes
  useEffect(() => {
    setSelection(null);
    setSelectionOverlayUrl(null);
  }, [activePlate?.id, activeSet.id]);

  // Update aligned selection overlay data URI from PNG base64
  useEffect(() => {
    if (selection?.matched && selection.preview_png_base64) {
      setSelectionOverlayUrl(`data:image/png;base64,${selection.preview_png_base64}`);
    } else {
      setSelectionOverlayUrl(null);
    }
  }, [selection]);

  // Load authorized Composite + Plate Mask + Tinted PNGs cleanly
  useEffect(() => {
    const ctrl = new AbortController();
    const created: string[] = [];
    setLoadingImages(true);

    const compUrl = getSeparationCompositeUrl(
      organizationId,
      job.id,
      activeSet.id,
      activeSet.composite_preview_asset_id
    );
    const maskPromise = activePlate
      ? fetchAuthorizedAssetBlobUrl(
          getSeparationPlateMaskUrl(
            organizationId,
            job.id,
            activeSet.id,
            activePlate.id,
            "mask",
            activePlate.mask_asset_id
          ),
          ctrl.signal
        ).catch(() => null)
      : Promise.resolve(null);
    const tintedPromise = activePlate
      ? fetchAuthorizedAssetBlobUrl(
          getSeparationPlateMaskUrl(
            organizationId,
            job.id,
            activeSet.id,
            activePlate.id,
            "tinted",
            activePlate.mask_asset_id
          ),
          ctrl.signal
        ).catch(() => null)
      : Promise.resolve(null);
    const srcPromise =
      viewerLayout === "overlay" && job.source_asset?.preview_status === "ready"
        ? fetchAuthorizedAssetBlobUrl(
            getAssetPreviewUrl(organizationId, job.id, job.source_asset.id),
            ctrl.signal
          ).catch(() => null)
        : Promise.resolve(null);

    void Promise.all([
      fetchAuthorizedAssetBlobUrl(compUrl, ctrl.signal).catch(() => null),
      maskPromise,
      tintedPromise,
      srcPromise,
    ])
      .then(([compObj, maskObj, tintedObj, srcObj]) => {
        if (ctrl.signal.aborted) {
          safeRevoke(compObj);
          safeRevoke(maskObj);
          safeRevoke(tintedObj);
          safeRevoke(srcObj);
          return;
        }
        if (compObj) created.push(compObj);
        if (maskObj) created.push(maskObj);
        if (tintedObj) created.push(tintedObj);
        if (srcObj) created.push(srcObj);
        setCompositeBlobUrl(compObj);
        setPlateMaskBlobUrl(maskObj);
        setPlateTintedBlobUrl(tintedObj);
        setSourceBlobUrl(srcObj);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) {
          setLoadingImages(false);
        }
      });

    return () => {
      ctrl.abort();
      created.forEach(safeRevoke);
    };
  }, [activePlate, activeSet, job.id, job.source_asset, organizationId, viewerLayout]);

  const clearOptimisticStrokeCanvas = useCallback(() => {
    const canvas = strokeCanvasRef.current;
    if (!canvas) {
      return;
    }
    const ctx = canvas.getContext("2d");
    if (ctx) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
  }, []);

  const syncFromEditHistory = useCallback(
    (hist: EditHistoryState, preferredHex?: string) => {
      setEditHistory(hist);
      const nextSet = hist.separation_set;
      onActiveSetUpdated(nextSet);
      if (preferredHex) {
        const match = nextSet.plates.find(
          (p) => p.colour_hex.toUpperCase() === preferredHex.toUpperCase()
        );
        if (match) {
          setSelectedPlateId(match.id);
        }
      }
      onActivityRefresh?.();
    },
    [onActiveSetUpdated, onActivityRefresh]
  );

  const commitOperation = useCallback(
    async (
      label: string,
      operationType: Parameters<typeof applyPlateEdit>[3]["operation_type"],
      plateId: string | null,
      parameters: Record<string, unknown>,
      options?: { selectPlateHexAfter?: string; clearSelectionAfter?: boolean }
    ) => {
      if (!canEditPlates || pendingAction) {
        return;
      }
      setPendingAction(label);
      setEditError(null);
      setSaveFailedMessage(null);
      const activeHex = options?.selectPlateHexAfter ?? activePlate?.colour_hex;
      try {
        const hist = await applyPlateEdit(organizationId, job.id, activeSet.id, {
          plate_id: plateId,
          operation_type: operationType,
          parameters,
        });
        syncFromEditHistory(hist, activeHex);
        if (options?.clearSelectionAfter) {
          setSelection(null);
        }
        onStatusAnnouncement?.(`${label} confirmed.`);
      } catch (err) {
        const msg = err instanceof ApiClientError ? err.message : `${label} failed cleanly.`;
        setEditError(msg);
        toast.error(msg);
      } finally {
        clearOptimisticStrokeCanvas();
        setPendingAction(null);
      }
    },
    [
      activePlate?.colour_hex,
      activeSet.id,
      canEditPlates,
      clearOptimisticStrokeCanvas,
      job.id,
      onStatusAnnouncement,
      organizationId,
      pendingAction,
      syncFromEditHistory,
      toast,
    ]
  );

  const handleUndo = useCallback(async () => {
    if (!canEditPlates || !canUndo || pendingAction) {
      return;
    }
    setPendingAction("Undoing edit...");
    setEditError(null);
    const keepHex = activePlate?.colour_hex;
    try {
      const hist = await undoPlateEdit(organizationId, job.id, activeSet.id);
      syncFromEditHistory(hist, keepHex);
      setSelection(null);
      onStatusAnnouncement?.("Undid last plate edit.");
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Unable to undo edit.";
      setEditError(msg);
      toast.error(msg);
    } finally {
      setPendingAction(null);
    }
  }, [
    activePlate?.colour_hex,
    activeSet.id,
    canEditPlates,
    canUndo,
    job.id,
    onStatusAnnouncement,
    organizationId,
    pendingAction,
    syncFromEditHistory,
    toast,
  ]);

  const handleRedo = useCallback(async () => {
    if (!canEditPlates || !canRedo || pendingAction) {
      return;
    }
    setPendingAction("Redoing edit...");
    setEditError(null);
    const keepHex = activePlate?.colour_hex;
    try {
      const hist = await redoPlateEdit(organizationId, job.id, activeSet.id);
      syncFromEditHistory(hist, keepHex);
      setSelection(null);
      onStatusAnnouncement?.("Redid plate edit.");
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Unable to redo edit.";
      setEditError(msg);
      toast.error(msg);
    } finally {
      setPendingAction(null);
    }
  }, [
    activePlate?.colour_hex,
    activeSet.id,
    canEditPlates,
    canRedo,
    job.id,
    onStatusAnnouncement,
    organizationId,
    pendingAction,
    syncFromEditHistory,
    toast,
  ]);

  const handleSaveRevision = useCallback(
    async (notesText?: string) => {
      if (!canEditPlates || pendingAction) {
        return;
      }
      setPendingAction("Saving revision...");
      setSaveFailedMessage(null);
      try {
        const hist = await saveSeparationRevision(organizationId, job.id, activeSet.id, {
          notes: notesText?.trim() || null,
        });
        syncFromEditHistory(hist, activePlate?.colour_hex);
        setSaveModalOpen(false);
        setSaveNotes("");
        onStatusAnnouncement?.(`Saved revision #${hist.separation_set.revision_number ?? "?"}.`);
        toast.success(
          `Saved edits as Revision #${hist.separation_set.revision_number ?? "?"} (baseline preserved).`
        );
      } catch (err) {
        const msg = err instanceof ApiClientError ? err.message : "Failed to save revision.";
        setSaveFailedMessage(msg);
        toast.error(msg);
      } finally {
        setPendingAction(null);
      }
    },
    [
      activePlate?.colour_hex,
      activeSet.id,
      canEditPlates,
      job.id,
      onStatusAnnouncement,
      organizationId,
      pendingAction,
      syncFromEditHistory,
      toast,
    ]
  );

  async function handleDiscardDraft() {
    if (!canEditPlates || !isWorkingDraft || pendingAction) {
      return;
    }
    setPendingAction("Discarding draft...");
    try {
      const nextState = await discardSeparationDraft(organizationId, job.id, activeSet.id);
      setDiscardConfirmOpen(false);
      onSeparationStateReplaced(nextState);
      onActivityRefresh?.();
      toast.info("Working edit draft discarded; baseline preserved.");
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to discard draft.");
    } finally {
      setPendingAction(null);
    }
  }

  async function handleToggleVisibility(plate: SeparationPlateItem) {
    if (!canEditPlates || updatingPlateId) {
      return;
    }
    setUpdatingPlateId(plate.id);
    try {
      const updated = await updateSeparationPlate(organizationId, job.id, activeSet.id, plate.id, {
        is_visible: !plate.is_visible,
      });
      onActiveSetUpdated(updated);
      onStatusAnnouncement?.(
        `${plate.name} is now ${!plate.is_visible ? "visible" : "hidden"} in composite reconstruction.`
      );
      onActivityRefresh?.();
    } catch (err) {
      toast.error(
        err instanceof ApiClientError ? err.message : "Unable to toggle plate visibility."
      );
    } finally {
      setUpdatingPlateId(null);
    }
  }

  // Documented global keyboard shortcuts when not typing in form controls (#11)
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      const inInput =
        tag === "input" ||
        tag === "textarea" ||
        tag === "select" ||
        Boolean(target?.isContentEditable);

      if (event.key === " " && !inInput) {
        setSpacePressed(true);
      }

      if (inInput) {
        return;
      }

      const isMod = event.ctrlKey || event.metaKey;
      if (isMod && event.key.toLowerCase() === "z" && !event.shiftKey) {
        event.preventDefault();
        void handleUndo();
        return;
      }
      if (
        (isMod && event.key.toLowerCase() === "y") ||
        (isMod && event.shiftKey && event.key.toLowerCase() === "z")
      ) {
        event.preventDefault();
        void handleRedo();
        return;
      }
      if (isMod && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if (canEditPlates && hasUnsavedEdits && !pendingAction) {
          setSaveModalOpen(true);
        }
        return;
      }

      if (isMod || event.altKey) {
        return;
      }

      const key = event.key.toLowerCase();
      if (key === "v") {
        setActiveTool("select");
      } else if (key === "h") {
        setActiveTool("pan");
      } else if (key === "b" && canEditPlates && !isLockedRevision) {
        setActiveTool("brush");
      } else if (key === "e" && canEditPlates && !isLockedRevision) {
        setActiveTool("erase");
      } else if (key === "g" && canEditPlates && !isLockedRevision) {
        setActiveTool("fill");
      } else if (event.key === "[") {
        setBrushSize((s) => Math.max(1, s - 2));
      } else if (event.key === "]") {
        setBrushSize((s) => Math.min(maxBrushSize, s + 2));
      } else if (event.key === "=" || event.key === "+") {
        event.preventDefault();
        const z = zoomAroundPoint(
          zoom,
          zoom * 1.25,
          pan.x,
          pan.y,
          viewportSize.w / 2,
          viewportSize.h / 2
        );
        setZoom(z.zoom);
        setPan({ x: z.panX, y: z.panY });
      } else if (event.key === "-") {
        event.preventDefault();
        const z = zoomAroundPoint(
          zoom,
          zoom / 1.25,
          pan.x,
          pan.y,
          viewportSize.w / 2,
          viewportSize.h / 2
        );
        setZoom(z.zoom);
        setPan({ x: z.panX, y: z.panY });
      } else if (event.key === "0") {
        event.preventDefault();
        applyFitZoom();
      } else if (event.key === "1") {
        event.preventDefault();
        applyActualSizeZoom();
      } else if (event.key === "?") {
        event.preventDefault();
        setShortcutsOpen(true);
      }
    };

    const onKeyUp = (event: KeyboardEvent) => {
      if (event.key === " ") {
        setSpacePressed(false);
      }
    };

    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  }, [
    applyActualSizeZoom,
    applyFitZoom,
    canEditPlates,
    handleRedo,
    handleUndo,
    hasUnsavedEdits,
    isLockedRevision,
    maxBrushSize,
    pan.x,
    pan.y,
    pendingAction,
    viewportSize.h,
    viewportSize.w,
    zoom,
  ]);

  // Capped backing resolution for high-FPS brush preview overlay on huge artwork (#12)
  const previewScale = useMemo(() => {
    const maxDim = Math.max(activeSet.canvas_width, activeSet.canvas_height, 1);
    return Math.min(1, 2048 / maxDim);
  }, [activeSet.canvas_height, activeSet.canvas_width]);

  const previewBufferW = Math.max(1, Math.round(activeSet.canvas_width * previewScale));
  const previewBufferH = Math.max(1, Math.round(activeSet.canvas_height * previewScale));

  const drawOptimisticDab = useCallback(
    (fromPt: [number, number] | null, toPt: [number, number], tool: "brush" | "erase") => {
      const canvas = strokeCanvasRef.current;
      if (!canvas) {
        return;
      }
      const ctx = canvas.getContext("2d");
      if (!ctx) {
        return;
      }
      ctx.save();
      ctx.strokeStyle = tool === "brush" ? (activePlate?.colour_hex ?? "#18366F") : "#EF4444";
      ctx.fillStyle = ctx.strokeStyle;
      ctx.globalAlpha = 0.65;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      const scaledSize = Math.max(1, brushSize * previewScale);
      const sx = toPt[0] * previewScale;
      const sy = toPt[1] * previewScale;
      if (!fromPt) {
        ctx.beginPath();
        ctx.arc(sx, sy, scaledSize / 2, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.lineWidth = scaledSize;
        ctx.beginPath();
        ctx.moveTo(fromPt[0] * previewScale, fromPt[1] * previewScale);
        ctx.lineTo(sx, sy);
        ctx.stroke();
      }
      ctx.restore();
    },
    [activePlate?.colour_hex, brushSize, previewScale]
  );

  function mapEventToImage(event: { clientX: number; clientY: number }) {
    const el = viewportRef.current;
    if (!el) {
      return { x: 0, y: 0, inBounds: false };
    }
    const rect = el.getBoundingClientRect();
    return screenToImagePoint(
      event.clientX,
      event.clientY,
      rect,
      zoom,
      pan.x,
      pan.y,
      activeSet.canvas_width,
      activeSet.canvas_height
    );
  }

  async function handleCanvasPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button === 1 || activeTool === "pan" || spacePressed) {
      event.preventDefault();
      if (typeof event.currentTarget.setPointerCapture === "function") {
        try {
          event.currentTarget.setPointerCapture(event.pointerId);
        } catch {
          // Synthetic test pointer events omit active pointer registration.
        }
      }
      panDragRef.current = {
        active: true,
        startClientX: event.clientX,
        startClientY: event.clientY,
        origPanX: pan.x,
        origPanY: pan.y,
      };
      return;
    }

    if ((event.button ?? 0) !== 0 || !activePlate) {
      return;
    }

    const pt = mapEventToImage(event);
    if (!pt.inBounds) {
      return;
    }

    if (activeTool === "select") {
      setPendingAction("Inspecting connected region...");
      try {
        const res = await selectPlateConnectedRegion(organizationId, job.id, activeSet.id, {
          plate_id: activePlate.id,
          seed_x: pt.x,
          seed_y: pt.y,
          connectivity,
        });
        setSelection(res);
        if (!res.matched && res.reason) {
          onStatusAnnouncement?.(res.reason);
        } else if (res.matched) {
          onStatusAnnouncement?.(`Selected connected region (${res.pixel_count} pixels).`);
        }
      } catch (err) {
        toast.error(err instanceof ApiClientError ? err.message : "Region inspection failed.");
      } finally {
        setPendingAction(null);
      }
      return;
    }

    if (!canEditPlates || isLockedRevision || pendingAction) {
      return;
    }

    if (activeTool === "fill") {
      await commitOperation("Flood fill", "fill", activePlate.id, {
        seed_x: pt.x,
        seed_y: pt.y,
        fill_mode: fillMode,
        connectivity,
      });
      return;
    }

    if (activeTool === "brush" || activeTool === "erase") {
      if (typeof event.currentTarget.setPointerCapture === "function") {
        try {
          event.currentTarget.setPointerCapture(event.pointerId);
        } catch {
          // Ignore synthetic test capture skips.
        }
      }
      strokeRef.current = {
        active: true,
        tool: activeTool,
        points: [[pt.x, pt.y]],
        lastPreviewPt: [pt.x, pt.y],
      };
      drawOptimisticDab(null, [pt.x, pt.y], activeTool);
    }
  }

  function handleCanvasPointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    const pt = mapEventToImage(event);
    setHoverPoint(pt);

    const drag = panDragRef.current;
    if (drag?.active) {
      setPan({
        x: drag.origPanX + (event.clientX - drag.startClientX),
        y: drag.origPanY + (event.clientY - drag.startClientY),
      });
      return;
    }

    const stroke = strokeRef.current;
    if (stroke?.active) {
      stroke.points.push([pt.x, pt.y]);
      drawOptimisticDab(stroke.lastPreviewPt, [pt.x, pt.y], stroke.tool);
      stroke.lastPreviewPt = [pt.x, pt.y];
    }
  }

  async function handleCanvasPointerUp(event: ReactPointerEvent<HTMLDivElement>) {
    if (panDragRef.current?.active) {
      panDragRef.current = null;
      return;
    }
    const stroke = strokeRef.current;
    if (!stroke?.active || !activePlate) {
      return;
    }
    strokeRef.current = null;
    if (typeof event.currentTarget.releasePointerCapture === "function") {
      try {
        event.currentTarget.releasePointerCapture(event.pointerId);
      } catch {
        // Ignore.
      }
    }
    const simplified = simplifyStrokePoints(stroke.points);
    await commitOperation(
      stroke.tool === "brush" ? "Brush stroke" : "Eraser stroke",
      stroke.tool,
      activePlate.id,
      {
        size: brushSize,
        points: simplified,
      }
    );
  }

  function handleCanvasWheel(event: ReactWheelEvent<HTMLDivElement>) {
    const el = viewportRef.current;
    if (!el) {
      return;
    }
    event.preventDefault();
    const rect = el.getBoundingClientRect();
    const factor = event.deltaY < 0 ? 1.18 : 1 / 1.18;
    const next = zoomAroundPoint(
      zoom,
      zoom * factor,
      pan.x,
      pan.y,
      event.clientX - rect.left,
      event.clientY - rect.top
    );
    setZoom(next.zoom);
    setPan({ x: next.panX, y: next.panY });
  }

  async function handlePreviewMorphology() {
    if (!activePlate || !canEditPlates || !sepState.config.enable_production_sensitive_ops) {
      return;
    }
    setPendingAction("Previewing morphology...");
    try {
      const res = await previewPlateMorphology(organizationId, job.id, activeSet.id, {
        plate_id: activePlate.id,
        operation: morphOp,
        radius_px: morphRadius,
      });
      setMorphPreview(res);
    } catch (err) {
      toast.error(err instanceof ApiClientError ? err.message : "Unable to preview morphology.");
    } finally {
      setPendingAction(null);
    }
  }

  function handleRevisionSelectChange(nextSetId: string) {
    if (nextSetId === activeSet.id) {
      return;
    }
    if (hasUnsavedEdits) {
      setPendingRevisionSwitchId(nextSetId);
      return;
    }
    void onSelectRevisionSet(nextSetId);
  }

  const effectiveToolCursor =
    activeTool === "pan" || spacePressed
      ? "cursor-grab active:cursor-grabbing"
      : activeTool === "brush" || activeTool === "erase"
        ? "cursor-crosshair"
        : "cursor-default";

  const showCompositePane =
    viewerLayout === "composite" || viewerLayout === "split" || viewerLayout === "overlay";
  const showActivePlateMaskOnly = viewerLayout === "plate_mask";
  const showActivePlateTinted = viewerLayout === "plate_tinted" || viewerLayout === "split";

  const effectiveSaveStatus = pendingAction
    ? { label: pendingAction, variant: "info" as const }
    : saveFailedMessage
      ? { label: "Save failed", variant: "danger" as const }
      : hasUnsavedEdits
        ? { label: `Unsaved changes (${unsavedEditCount})`, variant: "warning" as const }
        : activeSet.is_baseline !== false && !isWorkingDraft
          ? { label: "Generated Baseline · Saved", variant: "success" as const }
          : { label: "Saved", variant: "success" as const };

  return (
    <div ref={rootRef} className="space-y-4 border-t border-border-subtle pt-4">
      {/* TOP BAR: Revision Status, Undo/Redo, Save Revision, View Mode & Shortcuts */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border-subtle bg-subtle/40 px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="font-semibold text-ink">
            Revision #{activeSet.revision_number ?? "?"}
          </span>
          <Badge variant={effectiveSaveStatus.variant} dot>
            {effectiveSaveStatus.label}
          </Badge>
          <Badge variant="accent" monospace>
            {activeSet.canvas_width} × {activeSet.canvas_height} px
          </Badge>
          <Badge variant="neutral" monospace>
            origin ({activeSet.origin_x}, {activeSet.origin_y})
          </Badge>
          <Badge variant="neutral">
            {activeSet.visible_plate_count}/{activeSet.plate_count} visible
          </Badge>
          {sepState.separation_sets.length > 1 && (
            <div className="flex items-center gap-1.5">
              <label htmlFor={revisionSelectId} className="font-medium text-ink">
                Revision:
              </label>
              <select
                id={revisionSelectId}
                value={activeSet.id}
                onChange={(e) => handleRevisionSelectChange(e.target.value)}
                className="ts-select min-h-[44px] rounded border border-border bg-surface px-2.5 text-xs text-ink"
              >
                {sepState.separation_sets.map((s) => (
                  <option key={s.id} value={s.id}>
                    Rev #{s.revision_number ?? "?"}{" "}
                    {s.has_unsaved_edits ? "(Unsaved draft)" : s.is_baseline ? "(Baseline)" : ""} ·{" "}
                    {s.plate_count} plates
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {canEditPlates && (
            <>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={!canUndo || Boolean(pendingAction) || isLockedRevision}
                onClick={() => void handleUndo()}
              >
                Undo
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={!canRedo || Boolean(pendingAction) || isLockedRevision}
                onClick={() => void handleRedo()}
              >
                Redo
              </Button>
              {isWorkingDraft && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  disabled={Boolean(pendingAction)}
                  onClick={() => setDiscardConfirmOpen(true)}
                >
                  Discard Draft
                </Button>
              )}
              <Button
                type="button"
                size="sm"
                variant="primary"
                disabled={!hasUnsavedEdits || Boolean(pendingAction) || isLockedRevision}
                loading={pendingAction === "Saving revision..."}
                onClick={() => setSaveModalOpen(true)}
              >
                Save Revision
              </Button>
            </>
          )}
          <Button
            type="button"
            size="sm"
            variant="ghost"
            aria-label="Keyboard shortcuts help"
            onClick={() => setShortcutsOpen(true)}
          >
            Shortcuts (?)
          </Button>
        </div>
      </div>

      {/* VIEW MODE & CANVAS DISPLAY BAR */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-border-subtle bg-subtle/30 px-3 py-2">
        <div
          role="toolbar"
          aria-label="Separation inspection view mode"
          className="flex flex-wrap items-center gap-1.5"
        >
          {(
            [
              ["split", "Side-by-Side"],
              ["composite", "Composite"],
              ["plate_tinted", "Isolated Ink Plate"],
              ["plate_mask", "Binary Mask (B&W)"],
              ...(job.source_asset?.preview_status === "ready"
                ? ([["overlay", "Source Overlay"]] as const)
                : []),
            ] as const
          ).map(([modeKey, label]) => (
            <button
              key={modeKey}
              type="button"
              aria-pressed={viewerLayout === modeKey}
              onClick={() => setViewerLayout(modeKey)}
              className={cn(
                "min-h-[44px] rounded border px-3 text-xs font-medium transition-colors",
                viewerLayout === modeKey
                  ? "border-accent bg-accent-solid text-white"
                  : "border-border bg-surface text-ink hover:bg-subtle"
              )}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs">
          {viewerLayout === "overlay" && (
            <div className="flex items-center gap-2">
              <label htmlFor={overlaySliderId} className="font-medium text-ink">
                Source Overlay ({sourceOverlayOpacity}%):
              </label>
              <div className="w-28">
                <input
                  id={overlaySliderId}
                  type="range"
                  min={0}
                  max={100}
                  step={5}
                  value={sourceOverlayOpacity}
                  aria-label="Source comparison opacity"
                  aria-valuetext={`${sourceOverlayOpacity}%`}
                  style={
                    {
                      "--control-value": String(sourceOverlayOpacity),
                      "--attr-min": "0",
                      "--attr-max": "100",
                    } as CSSProperties
                  }
                  onChange={(e) => setSourceOverlayOpacity(Number(e.target.value))}
                  className="ts-range"
                />
              </div>
            </div>
          )}

          <div className="flex items-center gap-1.5">
            <label htmlFor={backdropSelectId} className="font-medium text-ink">
              Backdrop:
            </label>
            <select
              id={backdropSelectId}
              value={backdrop}
              onChange={(e) => setBackdrop(e.target.value as BackdropStyle)}
              className="ts-select min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
            >
              <option value="checker">Checkerboard</option>
              <option value="ivory">Ivory (#FAF9F5)</option>
              <option value="obsidian">Dark Fabric (#0F172A)</option>
            </select>
          </div>
        </div>
      </div>

      {editError && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded border border-status-dangerBorder bg-status-dangerBg px-3 py-2 text-xs text-status-dangerText"
        >
          <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{editError}</span>
        </div>
      )}

      {saveFailedMessage && (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded border border-status-dangerBorder bg-status-dangerBg px-3 py-2 text-xs text-status-dangerText"
        >
          <span>Save failed: {saveFailedMessage}. Unsaved edits are preserved in your draft.</span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void handleSaveRevision(saveNotes)}
          >
            Retry Save
          </Button>
        </div>
      )}

      {/* FOCUSED THREE-COLUMN WORKSPACE SHELL */}
      <div className="grid gap-4 xl:grid-cols-12">
        {/* LEFT COLUMN: Editing Tools + Independent Plate List */}
        <div className="min-w-0 space-y-4 xl:col-span-3">
          <div className="space-y-2 rounded-md border border-border-subtle bg-surface p-3">
            <p className="text-xs font-semibold uppercase tracking-wider text-muted">
              Workspace Tools
            </p>
            <div
              role="toolbar"
              aria-label="Plate editing tools"
              className="grid grid-cols-2 gap-1.5"
            >
              {(
                [
                  ["select", "Select (V)", false],
                  ["pan", "Pan (H)", false],
                  ["brush", "Brush (B)", true],
                  ["erase", "Eraser (E)", true],
                  ["fill", "Fill (G)", true],
                ] as const
              ).map(([toolKey, label, requiresEdit]) => {
                const disabled = requiresEdit && (!canEditPlates || isLockedRevision);
                return (
                  <button
                    key={toolKey}
                    type="button"
                    aria-pressed={activeTool === toolKey}
                    disabled={disabled}
                    title={
                      disabled
                        ? isLockedRevision
                          ? "Approved/locked revision: editing disabled"
                          : "Read-only role cannot edit plate masks"
                        : TOOL_LABELS[toolKey]
                    }
                    onClick={() => setActiveTool(toolKey)}
                    className={cn(
                      "min-h-[44px] rounded border px-2.5 text-xs font-medium transition-colors",
                      activeTool === toolKey
                        ? "border-accent bg-accent-solid text-white"
                        : "border-border bg-surface text-ink hover:bg-subtle",
                      disabled && "cursor-not-allowed opacity-50"
                    )}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
            {!canEditPlates && (
              <p className="text-[11px] text-muted">
                Read-only inspection enabled (Viewer role). Select/Zoom/Pan remain available.
              </p>
            )}
          </div>

          <div className="space-y-2 rounded-md border border-border-subtle bg-surface p-3">
            <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-muted">
              <span>Generated Plates ({activeSet.plates.length})</span>
              <span className="flex items-center gap-1 font-normal normal-case">
                <InfoIcon className="h-3.5 w-3.5" /> 0,0 aligned
              </span>
            </div>

            <ul className="space-y-2">
              {activeSet.plates.map((plate, idx) => {
                const isActive = activePlate?.id === plate.id;
                const pixelCnt = Number(plate.swatch_metadata_json?.["pixel_count"] ?? 0);
                const cov = Number(plate.swatch_metadata_json?.["coverage_percent"] ?? 0);
                return (
                  <li
                    key={plate.id}
                    className={cn(
                      "flex items-center justify-between gap-2 rounded-md border bg-surface p-2 transition-colors",
                      isActive ? "border-accent ring-1 ring-accent" : "border-border-subtle"
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => setSelectedPlateId(plate.id)}
                      className="flex min-h-[44px] min-w-0 flex-1 items-center gap-2 text-left"
                    >
                      <span
                        data-colour-swatch="true"
                        className="ts-colour-swatch h-6 w-6 shrink-0 rounded border border-border-strong"
                        style={{ backgroundColor: plate.colour_hex }}
                      />
                      <div className="min-w-0 flex-1 text-xs">
                        <div className="flex items-center gap-1">
                          <p className="truncate font-semibold text-ink">
                            #{idx + 1} {plate.name}
                          </p>
                          {isActive && <Badge variant="accent">Active</Badge>}
                          {pixelCnt === 0 && (
                            <Badge variant="warning">
                              <AlertTriangleIcon className="h-3 w-3" /> Empty
                            </Badge>
                          )}
                        </div>
                        <p className="font-mono text-[11px] text-muted">
                          {plate.colour_hex} · {cov.toFixed(1)}% · {plate.canvas_width}×
                          {plate.canvas_height}
                        </p>
                      </div>
                    </button>

                    {canEditPlates && (
                      <Button
                        type="button"
                        size="sm"
                        variant={plate.is_visible ? "outline" : "ghost"}
                        loading={updatingPlateId === plate.id}
                        aria-label={plate.is_visible ? `Hide ${plate.name}` : `Show ${plate.name}`}
                        aria-pressed={plate.is_visible}
                        onClick={() => void handleToggleVisibility(plate)}
                      >
                        {plate.is_visible ? "Visible" : "Hidden"}
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        </div>

        {/* CENTER COLUMN: Main Interactive Zoom/Pan Canvas & Status Bar */}
        <div className="min-w-0 space-y-2 xl:col-span-6">
          {/* Canvas Navigation Controls */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border-subtle bg-surface px-3 py-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <Button type="button" size="sm" variant="outline" onClick={() => applyFitZoom()}>
                Fit (0)
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={applyActualSizeZoom}>
                100% (1)
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                aria-label="Zoom out"
                onClick={() => {
                  const res = zoomAroundPoint(
                    zoom,
                    zoom / 1.25,
                    pan.x,
                    pan.y,
                    viewportSize.w / 2,
                    viewportSize.h / 2
                  );
                  setZoom(res.zoom);
                  setPan({ x: res.panX, y: res.panY });
                }}
              >
                -
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                aria-label="Zoom in"
                onClick={() => {
                  const res = zoomAroundPoint(
                    zoom,
                    zoom * 1.25,
                    pan.x,
                    pan.y,
                    viewportSize.w / 2,
                    viewportSize.h / 2
                  );
                  setZoom(res.zoom);
                  setPan({ x: res.panX, y: res.panY });
                }}
              >
                +
              </Button>
              <select
                aria-label="Zoom preset"
                value={
                  [0.25, 0.5, 1, 2, 4, 8].find((z) => Math.abs(zoom - z) < 0.01)
                    ? String(Math.round(zoom * 100))
                    : ""
                }
                onChange={(e) => {
                  const pct = Number(e.target.value);
                  if (Number.isFinite(pct) && pct > 0) {
                    const nextZ = pct / 100;
                    const centered = centerCanvasInViewport(
                      viewportSize.w,
                      viewportSize.h,
                      activeSet.canvas_width,
                      activeSet.canvas_height,
                      nextZ
                    );
                    setZoom(nextZ);
                    setPan({ x: centered.panX, y: centered.panY });
                  }
                }}
                className="ts-select min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
              >
                <option value="">{Math.round(zoom * 100)}%</option>
                <option value="25">25%</option>
                <option value="50">50%</option>
                <option value="100">100%</option>
                <option value="200">200%</option>
                <option value="400">400%</option>
                <option value="800">800%</option>
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setExpandedWorkspace((v) => !v)}
              >
                {expandedWorkspace ? "Compact Canvas" : "Expand Canvas"}
              </Button>
            </div>
          </div>

          {/* Interactive Viewport Stage */}
          <div
            className={cn(
              "grid gap-3",
              viewerLayout === "split" ? "md:grid-cols-2" : "grid-cols-1"
            )}
          >
            {viewerLayout === "split" && (
              <div className="space-y-1 rounded border border-border-subtle bg-surface p-2">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium text-ink">
                    Reconstructed Composite ({activeSet.visible_plate_count} visible)
                  </span>
                  {loadingImages && <span className="text-muted">Syncing…</span>}
                </div>
                <div
                  className={cn(
                    "relative overflow-hidden rounded border border-border-subtle",
                    expandedWorkspace ? "h-[520px]" : "h-[360px]",
                    getBackdropClasses(backdrop)
                  )}
                >
                  {compositeBlobUrl ? (
                    <div
                      style={{
                        position: "absolute",
                        left: 0,
                        top: 0,
                        width: activeSet.canvas_width,
                        height: activeSet.canvas_height,
                        transformOrigin: "0 0",
                        transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
                      }}
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={compositeBlobUrl}
                        alt={`Composite reconstruction for Revision #${activeSet.revision_number ?? ""}`}
                        draggable={false}
                        style={{
                          width: activeSet.canvas_width,
                          height: activeSet.canvas_height,
                          imageRendering: zoom >= 2 ? "pixelated" : "auto",
                        }}
                        className="pointer-events-none block select-none"
                      />
                    </div>
                  ) : (
                    <div className="flex h-full items-center justify-center">
                      <span className="rounded bg-surface/90 px-3 py-1.5 text-xs font-medium text-ink shadow-sm">
                        {loadingImages ? "Loading composite…" : "Composite unavailable"}
                      </span>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* PRIMARY INTERACTIVE EDITOR CANVAS */}
            <div className="space-y-1 rounded border border-border-subtle bg-surface p-2">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-ink">
                  {showCompositePane && viewerLayout !== "split"
                    ? viewerLayout === "overlay"
                      ? `Composite + Source Overlay (${sourceOverlayOpacity}%)`
                      : `Reconstructed Composite (${activeSet.visible_plate_count} visible)`
                    : activePlate
                      ? `Active Plate: ${activePlate.name} (${activePlate.colour_hex})`
                      : "No plate selected"}
                </span>
                <span className="font-mono text-muted">
                  {showActivePlateMaskOnly
                    ? "Binary Mask"
                    : showActivePlateTinted
                      ? "Aligned Tinted"
                      : "Interactive Canvas"}
                </span>
              </div>

              <p id={canvasHelpId} className="visually-hidden">
                {activePlate
                  ? `Showing ${activePlate.name} (${activePlate.colour_hex}) on ${activeSet.canvas_width} by ${activeSet.canvas_height} pixel canvas at ${Math.round(zoom * 100)}% zoom.`
                  : `Showing composite separation canvas (${activeSet.canvas_width} by ${activeSet.canvas_height} pixels) at ${Math.round(zoom * 100)}% zoom.`}{" "}
                Use arrow keys to pan while focused, Fit or 100% buttons to zoom, or the inspector
                tabs to edit plate colours, visibility, morphology, and swatch regions via keyboard
                controls.
              </p>

              <div
                ref={viewportRef}
                role="region"
                tabIndex={0}
                aria-label="Interactive plate inspection and editing canvas"
                aria-describedby={canvasHelpId}
                onKeyDown={(e) => {
                  const panStep = e.shiftKey ? 80 : 24;
                  if (e.key === "ArrowLeft") {
                    e.preventDefault();
                    setPan((prev) => ({ x: prev.x + panStep, y: prev.y }));
                  } else if (e.key === "ArrowRight") {
                    e.preventDefault();
                    setPan((prev) => ({ x: prev.x - panStep, y: prev.y }));
                  } else if (e.key === "ArrowUp") {
                    e.preventDefault();
                    setPan((prev) => ({ x: prev.x, y: prev.y + panStep }));
                  } else if (e.key === "ArrowDown") {
                    e.preventDefault();
                    setPan((prev) => ({ x: prev.x, y: prev.y - panStep }));
                  }
                }}
                onPointerDown={(e) => void handleCanvasPointerDown(e)}
                onPointerMove={handleCanvasPointerMove}
                onPointerUp={(e) => void handleCanvasPointerUp(e)}
                onPointerLeave={() => {
                  setHoverPoint(null);
                  if (strokeRef.current?.active) {
                    void handleCanvasPointerUp({
                      pointerId: -1,
                      currentTarget: viewportRef.current,
                    } as unknown as ReactPointerEvent<HTMLDivElement>);
                  }
                }}
                onWheel={handleCanvasWheel}
                className={cn(
                  "relative touch-none overflow-hidden rounded border border-border-subtle",
                  expandedWorkspace ? "h-[520px]" : "h-[360px]",
                  effectiveToolCursor,
                  showActivePlateMaskOnly ? "bg-black" : getBackdropClasses(backdrop)
                )}
              >
                {/* Unified Origin (0,0) Aligned Stage */}
                <div
                  style={{
                    position: "absolute",
                    left: 0,
                    top: 0,
                    width: activeSet.canvas_width,
                    height: activeSet.canvas_height,
                    transformOrigin: "0 0",
                    transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
                  }}
                >
                  {/* Base Plate / Composite Raster */}
                  {viewerLayout === "composite" && compositeBlobUrl && (
                    /* eslint-disable-next-line @next/next/no-img-element */
                    <img
                      src={compositeBlobUrl}
                      alt={`Composite reconstruction for Revision #${activeSet.revision_number ?? ""}`}
                      draggable={false}
                      style={{
                        width: activeSet.canvas_width,
                        height: activeSet.canvas_height,
                        imageRendering: zoom >= 2 ? "pixelated" : "auto",
                      }}
                      className="pointer-events-none block select-none"
                    />
                  )}

                  {viewerLayout === "overlay" && (
                    <>
                      {compositeBlobUrl && (
                        /* eslint-disable-next-line @next/next/no-img-element */
                        <img
                          src={compositeBlobUrl}
                          alt="Reconstructed composite layer"
                          draggable={false}
                          style={{
                            width: activeSet.canvas_width,
                            height: activeSet.canvas_height,
                            imageRendering: zoom >= 2 ? "pixelated" : "auto",
                          }}
                          className="pointer-events-none block select-none"
                        />
                      )}
                      {sourceBlobUrl && (
                        /* eslint-disable-next-line @next/next/no-img-element */
                        <img
                          src={sourceBlobUrl}
                          alt="Source artwork comparison overlay"
                          draggable={false}
                          style={{
                            position: "absolute",
                            left: 0,
                            top: 0,
                            width: activeSet.canvas_width,
                            height: activeSet.canvas_height,
                            opacity: sourceOverlayOpacity / 100,
                            imageRendering: zoom >= 2 ? "pixelated" : "auto",
                          }}
                          className="pointer-events-none block select-none"
                        />
                      )}
                    </>
                  )}

                  {showActivePlateMaskOnly && plateMaskBlobUrl && (
                    /* eslint-disable-next-line @next/next/no-img-element */
                    <img
                      src={plateMaskBlobUrl}
                      alt={`Aligned binary mask for ${activePlate?.name ?? "plate"}`}
                      draggable={false}
                      style={{
                        width: activeSet.canvas_width,
                        height: activeSet.canvas_height,
                        imageRendering: zoom >= 2 ? "pixelated" : "auto",
                      }}
                      className="pointer-events-none block select-none"
                    />
                  )}

                  {showActivePlateTinted && plateTintedBlobUrl && (
                    /* eslint-disable-next-line @next/next/no-img-element */
                    <img
                      src={plateTintedBlobUrl}
                      alt={`Aligned tinted preview for ${activePlate?.name ?? "plate"}`}
                      draggable={false}
                      style={{
                        width: activeSet.canvas_width,
                        height: activeSet.canvas_height,
                        imageRendering: zoom >= 2 ? "pixelated" : "auto",
                      }}
                      className="pointer-events-none block select-none"
                    />
                  )}

                  {/* Connected-Region Selection Highlight Overlay (origin 0,0) */}
                  {selectionOverlayUrl && (
                    /* eslint-disable-next-line @next/next/no-img-element */
                    <img
                      src={selectionOverlayUrl}
                      alt="Selected connected region overlay"
                      draggable={false}
                      style={{
                        position: "absolute",
                        left: 0,
                        top: 0,
                        width: activeSet.canvas_width,
                        height: activeSet.canvas_height,
                        imageRendering: zoom >= 2 ? "pixelated" : "auto",
                      }}
                      className="pointer-events-none block select-none"
                    />
                  )}

                  {/* Optimistic Stroke Preview Canvas (capped backing buffer for large images) */}
                  <canvas
                    ref={strokeCanvasRef}
                    aria-hidden="true"
                    width={previewBufferW}
                    height={previewBufferH}
                    style={{
                      position: "absolute",
                      left: 0,
                      top: 0,
                      width: activeSet.canvas_width,
                      height: activeSet.canvas_height,
                    }}
                    className="pointer-events-none"
                  />
                </div>

                {/* Aligned Brush / Eraser Cursor Feedback Ring */}
                {(activeTool === "brush" || activeTool === "erase") && hoverPoint?.inBounds && (
                  <div
                    aria-hidden="true"
                    style={{
                      position: "absolute",
                      left: pan.x + (hoverPoint.x + 0.5) * zoom,
                      top: pan.y + (hoverPoint.y + 0.5) * zoom,
                      width: Math.max(4, brushSize * zoom),
                      height: Math.max(4, brushSize * zoom),
                      transform: "translate(-50%, -50%)",
                    }}
                    className={cn(
                      "pointer-events-none rounded-full border",
                      activeTool === "brush"
                        ? "border-accent bg-accent/10"
                        : "border-rose-600 bg-rose-500/10"
                    )}
                  />
                )}
              </div>
            </div>
          </div>

          {/* BOTTOM STATUS BAR (SRS FR-EDIT-001 / Frontend Spec §7.8) */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-border-subtle bg-subtle/40 px-3 py-1.5 font-mono text-[11px] text-muted">
            <div className="flex flex-wrap items-center gap-3">
              <span>
                Canvas: {activeSet.canvas_width}×{activeSet.canvas_height}
              </span>
              <span>Zoom: {Math.round(zoom * 100)}%</span>
              <span>
                Cursor: {hoverPoint?.inBounds ? `(${hoverPoint.x}, ${hoverPoint.y})` : "—"}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <span>Plate: {activePlate?.name ?? "None"}</span>
              <span>Tool: {TOOL_LABELS[activeTool]}</span>
              {selection?.matched && (
                <span className="text-accent-text">Sel: {selection.pixel_count} px</span>
              )}
            </div>
          </div>
        </div>

        {/* RIGHT COLUMN: Context-Sensitive Inspector Tabs */}
        <div className="min-w-0 rounded-md border border-border-subtle bg-surface p-3 xl:col-span-3">
          <Tabs
            label="Plate inspector sections"
            defaultTabId="tools"
            items={[
              {
                id: "tools",
                label: "Tools",
                content: (
                  <div className="space-y-4 text-xs">
                    {/* Brush Size Slider (per Modern Web Guidance `slider`) */}
                    <div className="space-y-1">
                      <div className="flex items-center justify-between">
                        <label htmlFor={brushSizeSliderId} className="font-medium text-ink">
                          Brush / Eraser Size
                        </label>
                        <span className="font-mono text-ink">{brushSize} px</span>
                      </div>
                      <input
                        id={brushSizeSliderId}
                        type="range"
                        min={1}
                        max={maxBrushSize}
                        step={1}
                        value={clampNumber(brushSize, 1, maxBrushSize)}
                        disabled={!canEditPlates || isLockedRevision}
                        aria-valuetext={`${brushSize} pixels`}
                        style={
                          {
                            "--control-value": String(clampNumber(brushSize, 1, maxBrushSize)),
                            "--attr-min": "1",
                            "--attr-max": String(maxBrushSize),
                          } as CSSProperties
                        }
                        onChange={(e) => setBrushSize(Number(e.target.value))}
                        className="ts-range"
                      />
                      <p className="text-[11px] text-muted">
                        Allowed range: 1–{maxBrushSize} px ([ and ] shortcuts)
                      </p>
                    </div>

                    {/* Fill & Connectivity */}
                    <div className="grid grid-cols-2 gap-2 border-t border-border-subtle pt-3">
                      <div className="space-y-1">
                        <label htmlFor={fillModeSelectId} className="block font-medium text-ink">
                          Fill Mode
                        </label>
                        <select
                          id={fillModeSelectId}
                          value={fillMode}
                          onChange={(e) => setFillMode(e.target.value as "add" | "erase")}
                          className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2 text-xs text-ink"
                        >
                          <option value="add">Add Foreground</option>
                          <option value="erase">Erase Island</option>
                        </select>
                      </div>
                      <div className="space-y-1">
                        <label
                          htmlFor={connectivitySelectId}
                          className="block font-medium text-ink"
                        >
                          Connectivity
                        </label>
                        <select
                          id={connectivitySelectId}
                          value={connectivity}
                          onChange={(e) => setConnectivity(Number(e.target.value) === 4 ? 4 : 8)}
                          className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2 text-xs text-ink"
                        >
                          <option value={8}>8-connected</option>
                          <option value={4}>4-connected</option>
                        </select>
                      </div>
                    </div>

                    {/* Connected Selection & Region Reassignment */}
                    <div className="space-y-2 border-t border-border-subtle pt-3">
                      <p className="font-semibold text-ink">Connected Region Selection</p>
                      {selection?.matched && selection.bounding_box ? (
                        <div className="space-y-2 rounded border border-status-infoBorder bg-status-infoBg p-2.5 text-status-infoText">
                          <p>
                            Selected{" "}
                            <strong className="font-mono">{selection.pixel_count} px</strong> (
                            {selection.bounding_box.width}×{selection.bounding_box.height} at{" "}
                            {selection.bounding_box.x},{selection.bounding_box.y})
                          </p>
                          {otherPlates.length > 0 && canEditPlates && !isLockedRevision && (
                            <div className="space-y-1.5">
                              <label htmlFor={reassignTargetId} className="block font-medium">
                                Reassign to plate:
                              </label>
                              <select
                                id={reassignTargetId}
                                value={reassignTargetPlateId}
                                onChange={(e) => setReassignTargetPlateId(e.target.value)}
                                className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2 text-xs text-ink"
                              >
                                {otherPlates.map((p) => (
                                  <option key={p.id} value={p.id}>
                                    {p.name} ({p.colour_hex})
                                  </option>
                                ))}
                              </select>
                              <div className="flex flex-wrap gap-1.5">
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="primary"
                                  disabled={Boolean(pendingAction)}
                                  onClick={() =>
                                    void commitOperation(
                                      "Reassign region",
                                      "recolour_region",
                                      activePlate?.id ?? null,
                                      {
                                        source_plate_id: selection.plate_id,
                                        target_plate_id: reassignTargetPlateId,
                                        seed_x: selection.seed_x,
                                        seed_y: selection.seed_y,
                                        connectivity: selection.connectivity,
                                      },
                                      { clearSelectionAfter: true }
                                    )
                                  }
                                >
                                  Reassign Region
                                </Button>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="outline"
                                  disabled={Boolean(pendingAction)}
                                  onClick={() =>
                                    void commitOperation(
                                      "Clear region",
                                      "fill",
                                      selection.plate_id,
                                      {
                                        seed_x: selection.seed_x,
                                        seed_y: selection.seed_y,
                                        fill_mode: "erase",
                                        connectivity: selection.connectivity,
                                      },
                                      { clearSelectionAfter: true }
                                    )
                                  }
                                >
                                  Erase Region
                                </Button>
                              </div>
                            </div>
                          )}
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            onClick={() => setSelection(null)}
                          >
                            Clear Selection
                          </Button>
                        </div>
                      ) : (
                        <div className="space-y-1.5 text-muted">
                          <p>
                            {selection && !selection.matched
                              ? selection.reason
                              : "Use Select (V) and click foreground ink on the active plate to inspect or reassign a connected region."}
                          </p>
                          <Button type="button" size="sm" variant="outline" disabled>
                            Reassign Region (Select foreground first)
                          </Button>
                        </div>
                      )}
                    </div>

                    {/* Structural Merge / Split */}
                    {canEditPlates && !isLockedRevision && activePlate && (
                      <div className="space-y-3 border-t border-border-subtle pt-3">
                        <p className="font-semibold text-ink">Merge & Split Plates</p>
                        {otherPlates.length > 0 && (
                          <div className="space-y-1.5">
                            <label htmlFor={mergeTargetId} className="block text-muted">
                              Merge <strong className="text-ink">{activePlate.name}</strong> into:
                            </label>
                            <div className="flex gap-1.5">
                              <select
                                id={mergeTargetId}
                                value={mergeTargetPlateId}
                                onChange={(e) => setMergeTargetPlateId(e.target.value)}
                                className="ts-select min-h-[44px] flex-1 rounded border border-border bg-surface px-2 text-xs text-ink"
                              >
                                {otherPlates.map((p) => (
                                  <option key={p.id} value={p.id}>
                                    {p.name} ({p.colour_hex})
                                  </option>
                                ))}
                              </select>
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={!mergeTargetPlateId || Boolean(pendingAction)}
                                onClick={() => setMergeConfirmOpen(true)}
                              >
                                Merge…
                              </Button>
                            </div>
                          </div>
                        )}

                        <div className="space-y-1.5 rounded border border-border-subtle bg-subtle/30 p-2.5">
                          <label htmlFor={splitModeId} className="block font-medium text-ink">
                            Split Active Plate
                          </label>
                          <select
                            id={splitModeId}
                            value={splitMode}
                            onChange={(e) =>
                              setSplitMode(e.target.value as "region" | "stray_islands")
                            }
                            className="ts-select min-h-[44px] w-full rounded border border-border bg-surface px-2 text-xs text-ink"
                          >
                            <option value="stray_islands">
                              Extract secondary islands to new plate
                            </option>
                            <option value="region">Split selected region to new plate</option>
                          </select>
                          <div className="grid grid-cols-2 gap-1.5">
                            <input
                              id={splitNameId}
                              aria-label="New split plate name"
                              value={splitNewName}
                              maxLength={128}
                              onChange={(e) => setSplitNewName(e.target.value)}
                              className="min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
                              placeholder="New plate name"
                            />
                            <input
                              id={splitHexId}
                              aria-label="New split plate hex colour"
                              value={splitNewHex}
                              maxLength={7}
                              onChange={(e) => setSplitNewHex(e.target.value)}
                              className="min-h-[44px] rounded border border-border bg-surface px-2 font-mono text-xs text-ink"
                              placeholder="#RRGGBB"
                            />
                          </div>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={
                              Boolean(pendingAction) ||
                              (splitMode === "region" && !selection?.matched)
                            }
                            onClick={() => setSplitConfirmOpen(true)}
                          >
                            {splitMode === "region" && !selection?.matched
                              ? "Select region to split"
                              : "Split Plate…"}
                          </Button>
                        </div>
                      </div>
                    )}

                    {/* Config-gated production-sensitive Morphology (TAD §8.4) */}
                    <div className="space-y-2 border-t border-border-subtle pt-3">
                      <p className="font-semibold text-ink">Morphological Adjustment</p>
                      {!sepState.config.enable_production_sensitive_ops ? (
                        <div className="rounded border border-status-warningBorder bg-status-warningBg px-2.5 py-2 text-[11px] text-status-warningText">
                          Geometry-altering morphology (dilate / erode / open / close) is gated off
                          until production tolerances are approved.
                        </div>
                      ) : (
                        <div className="space-y-2">
                          <div className="grid grid-cols-2 gap-1.5">
                            <select
                              id={morphOpId}
                              aria-label="Morphology operation"
                              value={morphOp}
                              onChange={(e) =>
                                setMorphOp(e.target.value as "dilate" | "erode" | "open" | "close")
                              }
                              className="ts-select min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
                            >
                              <option value="dilate">Dilate</option>
                              <option value="erode">Erode</option>
                              <option value="open">Open</option>
                              <option value="close">Close</option>
                            </select>
                            <input
                              id={morphRadiusId}
                              type="number"
                              aria-label="Morphology radius in pixels"
                              min={1}
                              max={maxMorphRadius}
                              value={morphRadius}
                              onChange={(e) =>
                                setMorphRadius(
                                  clampNumber(Number(e.target.value), 1, maxMorphRadius)
                                )
                              }
                              className="min-h-[44px] rounded border border-border bg-surface px-2 font-mono text-xs text-ink"
                            />
                          </div>
                          <div className="flex flex-wrap gap-1.5">
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              disabled={!canEditPlates || !activePlate || Boolean(pendingAction)}
                              onClick={() => void handlePreviewMorphology()}
                            >
                              Preview Change
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="primary"
                              disabled={!morphPreview || !canEditPlates || Boolean(pendingAction)}
                              onClick={() =>
                                activePlate &&
                                void commitOperation(
                                  `Morphology ${morphOp}`,
                                  "morphology",
                                  activePlate.id,
                                  { operation: morphOp, radius_px: morphRadius }
                                )
                              }
                            >
                              Apply Morphology
                            </Button>
                          </div>
                          {morphPreview && (
                            <p className="font-mono text-[11px] text-muted">
                              Preview: {morphPreview.pixel_count.toLocaleString()} px (
                              {morphPreview.coverage_percent.toFixed(2)}%)
                            </p>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                ),
              },
              {
                id: "swatch",
                label: "Plate Info",
                content: activePlate ? (
                  <div className="space-y-3 text-xs">
                    <form
                      className="space-y-2.5"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void commitOperation(
                          "Update swatch metadata",
                          "update_swatch",
                          activePlate.id,
                          {
                            name: swatchName,
                            colour_hex: swatchHex,
                            swatch_code: swatchCode,
                            notes: swatchNotes,
                          },
                          { selectPlateHexAfter: swatchHex }
                        );
                      }}
                    >
                      <Input
                        label="Plate Name"
                        name="plate_name"
                        value={swatchName}
                        maxLength={128}
                        disabled={!canEditPlates || isLockedRevision}
                        onChange={(e) => setSwatchName(e.target.value)}
                      />
                      <div className="flex items-end gap-2">
                        <div className="flex-1">
                          <Input
                            label="Swatch HEX"
                            name="plate_hex"
                            value={swatchHex}
                            maxLength={7}
                            disabled={!canEditPlates || isLockedRevision}
                            onChange={(e) => setSwatchHex(e.target.value)}
                          />
                        </div>
                        <input
                          type="color"
                          aria-label="Pick swatch colour"
                          value={/^#[0-9A-Fa-f]{6}$/.test(swatchHex) ? swatchHex : "#18366F"}
                          disabled={!canEditPlates || isLockedRevision}
                          onChange={(e) => setSwatchHex(e.target.value.toUpperCase())}
                          className="ts-colour-swatch h-[44px] w-[44px] shrink-0 cursor-pointer rounded border border-border bg-surface p-0.5"
                        />
                      </div>
                      <Input
                        label="Swatch Reference Code (optional)"
                        name="swatch_code"
                        value={swatchCode}
                        maxLength={64}
                        disabled={!canEditPlates || isLockedRevision}
                        onChange={(e) => setSwatchCode(e.target.value)}
                      />
                      <Input
                        label="Notes (optional)"
                        name="swatch_notes"
                        value={swatchNotes}
                        maxLength={300}
                        disabled={!canEditPlates || isLockedRevision}
                        onChange={(e) => setSwatchNotes(e.target.value)}
                      />
                      {canEditPlates && !isLockedRevision && (
                        <Button
                          type="submit"
                          size="sm"
                          variant="primary"
                          disabled={Boolean(pendingAction) || !swatchName.trim()}
                        >
                          Update Plate & Swatch
                        </Button>
                      )}
                    </form>

                    <dl className="space-y-1.5 border-t border-border-subtle pt-3 text-[11px]">
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted">Plate ID</dt>
                        <dd className="font-mono text-ink">{activePlate.id.slice(0, 12)}…</dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted">Dimensions & Origin</dt>
                        <dd className="font-mono text-ink">
                          {activePlate.canvas_width}×{activePlate.canvas_height} @ (
                          {activePlate.origin_x},{activePlate.origin_y})
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted">Coverage</dt>
                        <dd className="font-mono text-ink">
                          {Number(
                            activePlate.swatch_metadata_json?.["coverage_percent"] ?? 0
                          ).toFixed(2)}
                          % (
                          {Number(
                            activePlate.swatch_metadata_json?.["pixel_count"] ?? 0
                          ).toLocaleString()}{" "}
                          px)
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted">Algorithm</dt>
                        <dd className="font-mono text-ink">
                          {activeSet.algorithm_name} v{activeSet.algorithm_version}
                        </dd>
                      </div>
                      <div className="flex justify-between gap-2">
                        <dt className="text-muted">Generated</dt>
                        <dd className="font-mono text-ink">
                          {formatTimestamp(activePlate.created_at)}
                        </dd>
                      </div>
                    </dl>
                  </div>
                ) : (
                  <p className="text-xs text-muted">Select a plate to inspect metadata.</p>
                ),
              },
              {
                id: "history",
                label: "History",
                badge: editHistory ? (
                  <Badge variant="neutral">{editHistory.operations.length}</Badge>
                ) : undefined,
                content: (
                  <div className="space-y-3 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-ink">Operation Stack</span>
                      <span className="font-mono text-muted">
                        Seq #{editHistory?.active_sequence_number ?? 0}
                      </span>
                    </div>

                    {editHistory && editHistory.operations.length > 0 ? (
                      <ol className="max-h-[320px] space-y-1.5 overflow-y-auto pr-1">
                        {[...editHistory.operations].reverse().map((op) => (
                          <li
                            key={op.id}
                            className={cn(
                              "rounded border px-2.5 py-2",
                              op.is_undone
                                ? "border-border-subtle bg-subtle/40 text-muted line-through"
                                : "border-border-subtle bg-surface text-ink"
                            )}
                          >
                            <div className="flex items-center justify-between gap-1">
                              <span className="font-medium">
                                #{op.sequence_number} {getOperationSummary(op)}
                              </span>
                              {op.is_undone && <Badge variant="neutral">Undone</Badge>}
                            </div>
                            <p className="mt-0.5 text-[11px] text-muted">
                              {formatTimestamp(op.created_at)}
                            </p>
                          </li>
                        ))}
                      </ol>
                    ) : (
                      <div className="flex items-start gap-2 rounded border border-border-subtle bg-subtle/40 p-2.5 text-muted">
                        <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-status-successText" />
                        <p>
                          No edits recorded on this revision yet. Generated separation baseline
                          stays preserved when editing.
                        </p>
                      </div>
                    )}
                  </div>
                ),
              },
            ]}
          />
        </div>
      </div>

      {/* KEYBOARD SHORTCUTS DIALOG (#11) */}
      <Dialog
        open={shortcutsOpen}
        onClose={() => setShortcutsOpen(false)}
        title="Plate Editor Keyboard Shortcuts"
        description="Shortcuts activate cleanly outside text fields and selects."
        size="sm"
        footer={
          <Button variant="primary" onClick={() => setShortcutsOpen(false)} autoFocus>
            Done
          </Button>
        }
      >
        <dl className="divide-y divide-border-subtle text-xs">
          {KEYBOARD_SHORTCUTS.map((row) => (
            <div key={row.keys} className="flex items-center justify-between gap-3 py-2">
              <dt className="font-mono font-semibold text-ink">{row.keys}</dt>
              <dd className="text-right text-muted">{row.action}</dd>
            </div>
          ))}
        </dl>
      </Dialog>

      {/* SAVE REVISION DIALOG (#9) */}
      <Dialog
        open={saveModalOpen}
        onClose={() => setSaveModalOpen(false)}
        title={`Save edits as Revision #${activeSet.revision_number ?? "?"}`}
        description="Commits your working edits cleanly while keeping previously generated baselines intact."
        size="sm"
        footer={
          <>
            <Button variant="outline" onClick={() => setSaveModalOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={pendingAction === "Saving revision..."}
              onClick={() => void handleSaveRevision(saveNotes)}
              autoFocus
            >
              Confirm Save Revision
            </Button>
          </>
        }
      >
        <Input
          label="Revision note (optional)"
          name="revision_save_notes"
          placeholder="e.g. Closed registration gap on chest emblem"
          maxLength={500}
          value={saveNotes}
          onChange={(e) => setSaveNotes(e.target.value)}
        />
      </Dialog>

      {/* DESTRUCTIVE STRUCTURAL CONFIRMATIONS */}
      <ConfirmDialog
        open={mergeConfirmOpen}
        onCancel={() => setMergeConfirmOpen(false)}
        onConfirm={() => {
          setMergeConfirmOpen(false);
          if (!activePlate || !mergeTargetPlateId) {
            return;
          }
          const targetPlate = activeSet.plates.find((p) => p.id === mergeTargetPlateId);
          void commitOperation(
            "Merge plates",
            "merge_plates",
            mergeTargetPlateId,
            { source_plate_id: activePlate.id, target_plate_id: mergeTargetPlateId },
            { selectPlateHexAfter: targetPlate?.colour_hex, clearSelectionAfter: true }
          );
        }}
        tone="danger"
        title="Merge plates?"
        description={`Unions "${activePlate?.name ?? ""}" into "${
          activeSet.plates.find((p) => p.id === mergeTargetPlateId)?.name ?? "target plate"
        }" and removes the source plate from this working revision (reversible via Undo).`}
        confirmLabel="Merge Plates"
      />

      <ConfirmDialog
        open={splitConfirmOpen}
        onCancel={() => setSplitConfirmOpen(false)}
        onConfirm={() => {
          setSplitConfirmOpen(false);
          if (!activePlate) {
            return;
          }
          void commitOperation(
            "Split plate",
            "split_plate",
            activePlate.id,
            {
              split_mode: splitMode,
              seed_x: selection?.seed_x,
              seed_y: selection?.seed_y,
              connectivity,
              new_plate_name: splitNewName.trim() || `${activePlate.name} (Split)`,
              new_colour_hex: splitNewHex.trim() || activePlate.colour_hex,
            },
            { clearSelectionAfter: true }
          );
        }}
        tone="primary"
        title="Split plate into a new colour channel?"
        description={
          splitMode === "region"
            ? `Moves the selected ${selection?.pixel_count ?? 0}-px region from "${activePlate?.name ?? ""}" into a new aligned plate.`
            : `Extracts disconnected secondary islands from "${activePlate?.name ?? ""}" into a new aligned plate.`
        }
        confirmLabel="Split Plate"
      />

      <ConfirmDialog
        open={discardConfirmOpen}
        onCancel={() => setDiscardConfirmOpen(false)}
        onConfirm={() => void handleDiscardDraft()}
        tone="danger"
        title="Discard uncommitted edit draft?"
        description="Permanently discards unsaved edits in this working draft and restores the prior saved or baseline revision."
        confirmLabel="Discard Draft"
      />

      <ConfirmDialog
        open={pendingRevisionSwitchId !== null}
        onCancel={() => setPendingRevisionSwitchId(null)}
        onConfirm={() => {
          const target = pendingRevisionSwitchId;
          setPendingRevisionSwitchId(null);
          if (target) {
            void onSelectRevisionSet(target);
          }
        }}
        tone="danger"
        title="Unsaved plate edits exist"
        description="Your current working draft has unsaved changes. Switch revision view anyway? (Your draft stays saved on the server until discarded.)"
        confirmLabel="Switch Revision"
      />
    </div>
  );
}
