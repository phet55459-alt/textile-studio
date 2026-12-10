"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type WheelEvent as ReactWheelEvent,
} from "react";

import { Button } from "@/components/ui/button";
import {
  AlertTriangleIcon,
  BrushIcon,
  BucketIcon,
  CheckIcon,
  CloseIcon,
  CompareIcon,
  EllipseSelectIcon,
  EraserIcon,
  HandIcon,
  LassoIcon,
  LineWeightIcon,
  LockIcon,
  MaximizeIcon,
  PipetteIcon,
  PolygonIcon,
  RectangleSelectIcon,
  RedoIcon,
  SmoothEdgeIcon,
  UndoIcon,
  UnlockIcon,
  WandIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from "@/components/ui/icons";
import { useToast } from "@/components/ui/toast";
import {
  centerCanvasInViewport,
  clampNumber,
  computeFitZoom,
  simplifyStrokePoints,
} from "@/features/projects/canvas-utils";
import { tip } from "@/components/ui/hint-layer";
import { cn } from "@/lib/cn";
import {
  ApiClientError,
  applyPlateEdit,
  discardSeparationDraft,
  getAssetPreviewUrl,
  getSeparationCompositeUrl,
  getSeparationEditHistory,
  getSeparationPlateMaskUrl,
  redoPlateEdit,
  saveSeparationRevision,
  undoPlateEdit,
} from "@/services/api-client";
import type {
  EditHistoryState,
  JobSeparationState,
  PlateEditApplyPayload,
  SeparationPlateItem,
  SeparationSetDetail,
} from "@/types/api";

import { boxSelectionPolygon } from "./selection-shapes";
import { useAuthorizedImage } from "./use-authorized-image";

/* ------------------------------------------------------------------------------------- */

export type EditorTool =
  "pan" | "brush" | "erase" | "bucket" | "lasso" | "lineweight" | "smooth" | "pick" | "cleanup";
type LassoShape = "free" | "polygon" | "rect" | "ellipse";
type SmoothLevel = "light" | "medium" | "strong";
/** Smoothing strength (Gaussian sigma) in artwork pixels; scaled to the screens' resolution. */
const SMOOTH_LEVELS: Record<SmoothLevel, number> = { light: 0.8, medium: 1.5, strong: 2.5 };
const MAX_SMOOTH_STRENGTH = 12;
type ViewMode = "all" | "focus" | "film";
/** Which pixels an edit may take: any, only one screen's (by sort order), or bare fabric. */
type PaintOver = "any" | "ground" | number;

const TOOLS: { id: EditorTool; label: string; key: string; icon: ReactNode; hint: string }[] = [
  {
    id: "pan",
    label: "Move",
    key: "H",
    icon: <HandIcon className="h-[18px] w-[18px]" />,
    hint: "Drag to move around the design. Hold Space to move with any tool.",
  },
  {
    id: "brush",
    label: "Paint",
    key: "B",
    icon: <BrushIcon className="h-[18px] w-[18px]" />,
    hint: "Paint the active screen. Painted pixels leave every other screen.",
  },
  {
    id: "erase",
    label: "Eraser",
    key: "E",
    icon: <EraserIcon className="h-[18px] w-[18px]" />,
    hint: "Remove the active screen's ink. The pixels print as bare fabric.",
  },
  {
    id: "bucket",
    label: "Fill area",
    key: "G",
    icon: <BucketIcon className="h-[18px] w-[18px]" />,
    hint: "Click an area: the whole connected area goes to the active screen.",
  },
  {
    id: "lasso",
    label: "Lasso",
    key: "L",
    icon: <LassoIcon className="h-[18px] w-[18px]" />,
    hint: "Draw around an area to give it to the active screen or clear it.",
  },
  {
    id: "lineweight",
    label: "Line weight",
    key: "W",
    icon: <LineWeightIcon className="h-[18px] w-[18px]" />,
    hint: "Thicken or thin the active screen's outlines by whole pixels. No gaps, no overlaps.",
  },
  {
    id: "smooth",
    label: "Smooth edges",
    key: "S",
    icon: <SmoothEdgeIcon className="h-[18px] w-[18px]" />,
    hint: "Brush over jagged, stair-stepped outlines to smooth them, or smooth a whole screen at once.",
  },
  {
    id: "pick",
    label: "Pick screen",
    key: "I",
    icon: <PipetteIcon className="h-[18px] w-[18px]" />,
    hint: "Click the design to make the screen that prints there active.",
  },
  {
    id: "cleanup",
    label: "Clean specks",
    key: "K",
    icon: <WandIcon className="h-[18px] w-[18px]" />,
    hint: "Remove specks and fill pinholes, on one screen or all of them.",
  },
];

/** Edits that change more than this share of the design get an inline "undo" prompt. */
const LARGE_EDIT_FRACTION = 0.15;
/** Fit margin that keeps the design clear of the floating view and zoom bars. */
const FIT_PADDING = 56;
const IS_MAC =
  typeof navigator !== "undefined" &&
  /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent);
const MOD_KEY = IS_MAC ? "⌘" : "Ctrl+";
const MIN_ZOOM = 0.05;
const MAX_ZOOM = 32;
const PIXEL_VIEW_ZOOM = 6;
const BRUSH_STORAGE_KEY = "ts.editor.brush";

interface PendingShape {
  id: number;
  kind: "stroke" | "lasso" | "dot";
  points: [number, number][];
  size: number;
  colour: string;
  erase: boolean;
  /** A Smooth edges stroke (drawn as a highlight, applied as a smoothing). */
  smooth?: boolean;
}

type QueueItem =
  | {
      id: number;
      kind: "edit";
      label: string;
      plateOrder: number | null;
      targetOrder?: number;
      /** Limit the edit to one screen's pixels (sort order) or bare fabric. */
      onlyOverOrder?: number | "ground";
      payload: Omit<PlateEditApplyPayload, "plate_id">;
      shape?: PendingShape;
    }
  | { id: number; kind: "undo" | "redo"; label: string; shape?: undefined };

/** Omit that keeps a union a union (the built-in one collapses it to the shared keys). */
type QueueInput = QueueItem extends infer T ? (T extends unknown ? Omit<T, "id"> : never) : never;

/**
 * Whether undo / redo will have something to act on once the queued work has run. Edits,
 * undos and redos all wait in one queue, so a quick Ctrl+Z, Ctrl+Z must count the first,
 * still-running undo instead of being ignored until it finishes.
 */
export function projectUndoRedo(
  base: {
    canUndo: boolean;
    canRedo: boolean;
    operations?: readonly { sequence_number: number; is_undone: boolean }[];
  },
  queuedKinds: readonly QueueItem["kind"][]
): { canUndo: boolean; canRedo: boolean } {
  const ops = base.operations ?? [];
  const active = ops.filter((o) => !o.is_undone);
  const lastActive = active.reduce((m, o) => Math.max(m, o.sequence_number), -Infinity);
  let undo = base.canUndo ? Math.max(1, active.length) : 0;
  let redo = base.canRedo
    ? Math.max(1, ops.filter((o) => o.is_undone && o.sequence_number > lastActive).length)
    : 0;
  for (const kind of queuedKinds) {
    if (kind === "edit") {
      undo += 1;
      redo = 0;
    } else if (kind === "undo") {
      if (undo > 0) {
        undo -= 1;
        redo += 1;
      }
    } else if (redo > 0) {
      redo -= 1;
      undo += 1;
    }
  }
  return { canUndo: undo > 0, canRedo: redo > 0 };
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiClientError ? err.message : fallback;
}

function isLocked(plate: SeparationPlateItem | undefined): boolean {
  return Boolean(plate?.swatch_metadata_json?.locked);
}

function coverageOf(plate: SeparationPlateItem): number | null {
  const v = plate.swatch_metadata_json?.coverage_percent;
  return typeof v === "number" ? v : null;
}

function hexToRgb(hex: string): [number, number, number] {
  const h = hex.replace("#", "");
  return [
    parseInt(h.slice(0, 2), 16) || 0,
    parseInt(h.slice(2, 4), 16) || 0,
    parseInt(h.slice(4, 6), 16) || 0,
  ];
}

function isTypingTarget(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) {
    return false;
  }
  const tag = t.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || t.isContentEditable;
}

function paintOverToValue(v: PaintOver): string {
  return typeof v === "number" ? `s:${v}` : v;
}

function paintOverFromValue(v: string): PaintOver {
  if (v.startsWith("s:")) {
    const n = Number(v.slice(2));
    return Number.isFinite(n) ? n : "any";
  }
  return v === "ground" ? "ground" : "any";
}

/** Two or three exclusive choices shown as one pill row (an ARIA radio group). */
function Segmented<T extends string>({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: T;
  onChange: (v: T) => void;
  options: readonly { id: T; label: string; help: string; icon?: ReactNode; kbd?: string }[];
}) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className={cn(
        "rounded-lg border border-border bg-surface p-0.5",
        options.length > 3 ? "grid grid-cols-2 gap-0.5" : "flex"
      )}
    >
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          role="radio"
          aria-checked={value === o.id}
          {...tip(o.help, o.kbd ? { kbd: o.kbd } : undefined)}
          onClick={() => onChange(o.id)}
          className={cn(
            "flex flex-1 items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium",
            value === o.id ? "bg-ink text-white" : "text-ink-secondary hover:bg-subtle"
          )}
        >
          {o.icon}
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Queue field for an edit limited to one screen or bare fabric; undefined for "any". */
function onlyOverField(v: PaintOver): { onlyOverOrder?: number | "ground" } {
  return v === "any" ? {} : { onlyOverOrder: v };
}

/**
 * Choice of the pixels an edit may take over: any, one other screen, or bare fabric.
 * Locked screens are listed but disabled (they never change), the active one is left out.
 */
function PaintOverSelect({
  label,
  help,
  anyLabel,
  value,
  onChange,
  plates,
  activeOrder,
  prefix = "Only over",
}: {
  label: string;
  help: string;
  anyLabel: string;
  prefix?: string;
  value: PaintOver;
  onChange: (v: PaintOver) => void;
  plates: SeparationPlateItem[];
  activeOrder: number | undefined;
}) {
  return (
    <label className="block space-y-1.5" {...tip(help)}>
      <span className="block text-xs font-medium text-ink-secondary">{label}</span>
      <select
        value={paintOverToValue(value)}
        onChange={(e) => onChange(paintOverFromValue(e.target.value))}
        aria-label={label}
        className="ts-select block h-9 w-full appearance-none rounded-md border border-border bg-surface pl-2.5 pr-8 text-xs text-ink focus:border-accent-text"
      >
        <option value="any">{anyLabel}</option>
        {plates.map((p, i) =>
          p.sort_order === activeOrder ? null : (
            <option key={p.id} value={`s:${p.sort_order}`} disabled={isLocked(p)}>
              {`${prefix} ${i + 1}. ${p.name}${isLocked(p) ? " (locked)" : ""}`}
            </option>
          )
        )}
        <option value="ground">{`${prefix} bare fabric`}</option>
      </select>
    </label>
  );
}

/* ------------------------------------------------------------------------------------- */

function StageImage({
  url,
  className,
  pixelated,
  onShown,
  imgRef,
  style,
}: Readonly<{
  url: string | null;
  className?: string;
  pixelated: boolean;
  onShown?: () => void;
  imgRef?: (el: HTMLImageElement | null) => void;
  style?: CSSProperties;
}>) {
  const { src } = useAuthorizedImage(url, { keepPrevious: true });
  if (!src) {
    return null;
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      ref={imgRef}
      src={src}
      alt=""
      draggable={false}
      onLoad={onShown}
      className={cn("pointer-events-none absolute inset-0 h-full w-full select-none", className)}
      style={{ imageRendering: pixelated ? "pixelated" : "auto", ...style }}
    />
  );
}

function ToolButton({
  active,
  label,
  shortcut,
  hint,
  onClick,
  disabled,
  children,
}: Readonly<{
  active?: boolean;
  label: string;
  shortcut?: string;
  hint?: string;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}>) {
  return (
    <button
      type="button"
      aria-label={shortcut ? `${label} (${shortcut})` : label}
      aria-pressed={active}
      {...tip(hint ?? label, { title: hint ? label : undefined, kbd: shortcut, side: "right" })}
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "relative inline-flex h-10 w-10 items-center justify-center rounded-xl transition-colors disabled:opacity-35",
        active
          ? "bg-ink text-white shadow-panel"
          : "text-ink-secondary hover:bg-subtle hover:text-ink"
      )}
    >
      {children}
      {shortcut && shortcut.length === 1 && (
        <span
          aria-hidden="true"
          className={cn(
            "absolute bottom-0.5 right-1 text-[8px] font-semibold",
            active ? "text-white/60" : "text-muted/70"
          )}
        >
          {shortcut}
        </span>
      )}
    </button>
  );
}

/* ------------------------------------------------------------------------------------- */

export interface ScreenEditorProps {
  organizationId: string;
  jobId: string;
  sourceAssetId: string | null;
  separationSet: SeparationSetDetail;
  canEdit: boolean;
  maxBrushPx?: number;
  /** Largest line-weight step (thicken / thin) the server accepts, in screen pixels. */
  maxMorphPx?: number;
  onSetChanged: (next: SeparationSetDetail) => void;
  onSaved: (next: SeparationSetDetail) => void;
  onDraftDiscarded: (state: JobSeparationState) => void;
  onClose: () => void;
}

/**
 * Rotary screen retouching: paint, erase, fill, lasso and clean screens directly on the
 * design. Every tool is exclusive -- a pixel given to one screen leaves all the others -- so
 * screens never overlap. Edits are applied on the server in order (strokes queue up while you
 * keep working) and stay in a draft until saved as a new revision.
 */
export function ScreenEditor({
  organizationId,
  jobId,
  sourceAssetId,
  separationSet,
  canEdit,
  maxBrushPx = 256,
  maxMorphPx = 5,
  onSetChanged,
  onSaved,
  onDraftDiscarded,
  onClose,
}: ScreenEditorProps) {
  const toast = useToast();
  const W = Math.max(1, separationSet.canvas_width);
  const H = Math.max(1, separationSet.canvas_height);
  const plates = useMemo(
    () => [...separationSet.plates].sort((a, b) => a.sort_order - b.sort_order),
    [separationSet.plates]
  );

  // Screens may be rebuilt at a multiple of the uploaded artwork (working resolution): brush
  // and speck sizes are kept in artwork pixels so they mean the same on every design.
  const workScale = useMemo(() => {
    const report = (separationSet.settings_json as Record<string, unknown> | null)?.input_report as
      Record<string, unknown> | undefined;
    const k =
      typeof report?.processing_scale === "number" ? Math.round(report.processing_scale) : 1;
    return k >= 1 && k <= 4 ? k : 1;
  }, [separationSet.settings_json]);
  const [tool, setTool] = useState<EditorTool>("brush");
  const [brushSize, setBrushSize] = useState<number>(() => {
    const fallback = Math.min(maxBrushPx, 12 * workScale);
    if (typeof window === "undefined") {
      return fallback;
    }
    const saved = Number(window.localStorage.getItem(BRUSH_STORAGE_KEY));
    return Number.isFinite(saved) && saved >= 1
      ? Math.max(1, Math.min(maxBrushPx, Math.round(saved * workScale)))
      : fallback;
  });
  const [lassoMode, setLassoMode] = useState<"add" | "erase">("add");
  const [lassoShape, setLassoShape] = useState<LassoShape>("free");
  const [smoothLevel, setSmoothLevel] = useState<SmoothLevel>("medium");
  const [smoothScope, setSmoothScope] = useState<"plate" | "all">("plate");
  const [smoothKeepFine, setSmoothKeepFine] = useState(true);
  const [paintOver, setPaintOver] = useState<PaintOver>("any");
  const [lineDir, setLineDir] = useState<"thicken" | "thin">("thicken");
  const [lineAmount, setLineAmount] = useState(1);
  const [lineAgainst, setLineAgainst] = useState<PaintOver>("any");
  // Corners placed so far in a straight-line lasso (re-renders the finish / cancel buttons).
  const [polyCorners, setPolyCorners] = useState(0);
  const [cleanupArea, setCleanupArea] = useState(8);
  const [cleanupScope, setCleanupScope] = useState<"plate" | "all">("all");
  const [activeOrder, setActiveOrder] = useState<number>(() => plates[0]?.sort_order ?? 0);
  const [view, setView] = useState<ViewMode>("all");
  const [compare, setCompare] = useState(false);
  const [compareX, setCompareX] = useState(0.5);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [viewport, setViewport] = useState({ w: 0, h: 0 });
  const [history, setHistory] = useState<EditHistoryState | null>(null);
  const [queuedKinds, setQueuedKinds] = useState<readonly QueueItem["kind"][]>([]);
  const queued = queuedKinds.length;
  const [shapes, setShapes] = useState<PendingShape[]>([]);
  const [confirmLeave, setConfirmLeave] = useState(false);
  const [finalBusy, setFinalBusy] = useState<null | "save" | "discard">(null);
  const [spaceDown, setSpaceDown] = useState(false);
  const [bigChange, setBigChange] = useState<{ text: string; pct: number } | null>(null);

  const viewportRef = useRef<HTMLDivElement>(null);
  const previewRef = useRef<HTMLCanvasElement>(null);
  const cursorRef = useRef<HTMLDivElement>(null);
  const compositeImgRef = useRef<HTMLImageElement | null>(null);
  const setIdRef = useRef(separationSet.id);
  const platesRef = useRef(plates);
  const queueRef = useRef<QueueItem[]>([]);
  const runningRef = useRef(false);
  const nextIdRef = useRef(1);
  const awaitingRef = useRef<{ shapeId: number; compositeId: string | null }[]>([]);
  const dragRef = useRef<
    | null
    | { kind: "pan"; sx: number; sy: number; px: number; py: number }
    | { kind: "stroke" | "lasso"; shape: PendingShape; anchor?: [number, number] }
    | { kind: "split" }
  >(null);
  // The view keeps fitting the design (also on window resizes) until the user zooms or pans.
  const followFitRef = useRef(true);
  // Shift+click continues a straight line from where the last paint / erase stroke ended.
  const lastStrokeEndRef = useRef<{ x: number; y: number; erase: boolean } | null>(null);
  // Straight-line lasso being placed corner by corner, and the pointer for its guide line.
  const polyRef = useRef<PendingShape | null>(null);
  const hoverRef = useRef<{ x: number; y: number; shift: boolean } | null>(null);

  useEffect(() => {
    setIdRef.current = separationSet.id;
    platesRef.current = plates;
  }, [plates, separationSet.id]);

  useEffect(() => {
    window.localStorage.setItem(
      BRUSH_STORAGE_KEY,
      String(Math.round((brushSize / workScale) * 10) / 10)
    );
  }, [brushSize, workScale]);

  const activePlate = plates.find((p) => p.sort_order === activeOrder) ?? plates[0];
  const activeColour = activePlate?.colour_hex;
  useEffect(() => {
    if (!plates.some((p) => p.sort_order === activeOrder) && plates[0]) {
      setActiveOrder(plates[0].sort_order);
    }
  }, [activeOrder, plates]);

  // "Only over" must name another screen that still exists: fall back to "any" otherwise.
  useEffect(() => {
    const valid = (v: PaintOver) =>
      typeof v !== "number" ||
      (v !== activePlate?.sort_order && plates.some((p) => p.sort_order === v));
    if (!valid(paintOver)) {
      setPaintOver("any");
    }
    if (!valid(lineAgainst)) {
      setLineAgainst("any");
    }
  }, [activePlate?.sort_order, lineAgainst, paintOver, plates]);
  const plateLabel = (v: PaintOver) => {
    if (v === "ground") {
      return "bare fabric";
    }
    return plates.find((p) => p.sort_order === v)?.name ?? "any ink";
  };

  /* -------------------------------- history -------------------------------- */

  useEffect(() => {
    let alive = true;
    void getSeparationEditHistory(organizationId, jobId, separationSet.id)
      .then((h) => alive && setHistory(h))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
    // only on open: later states arrive with each edit response
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const dirty = history?.has_unsaved_edits ?? Boolean(separationSet.has_unsaved_edits);
  const unsavedCount = history?.unsaved_edit_count ?? separationSet.unsaved_edit_count ?? 0;
  // A draft whose edits were all undone has nothing to save; closing the editor just drops it.
  const hasEdits = dirty && unsavedCount > 0;
  const { canUndo, canRedo } = projectUndoRedo(
    {
      canUndo: history?.can_undo ?? Boolean(separationSet.can_undo),
      canRedo: history?.can_redo ?? Boolean(separationSet.can_redo),
      operations: history?.operations,
    },
    queuedKinds
  );

  useEffect(() => {
    if (!hasEdits) {
      return;
    }
    const guard = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [hasEdits]);

  /* -------------------------------- viewport -------------------------------- */

  useEffect(() => {
    const el = viewportRef.current;
    if (!el || typeof ResizeObserver === "undefined") {
      return;
    }
    const update = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        setViewport({ w: r.width, h: r.height });
      }
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const fitZoom = useMemo(
    () => computeFitZoom(viewport.w, viewport.h, W, H, FIT_PADDING),
    [H, W, viewport]
  );

  const fit = useCallback(() => {
    followFitRef.current = true;
    if (viewport.w <= 0 || viewport.h <= 0) {
      return;
    }
    const z = computeFitZoom(viewport.w, viewport.h, W, H, FIT_PADDING);
    const c = centerCanvasInViewport(viewport.w, viewport.h, W, H, z);
    setZoom(z);
    setPan({ x: c.panX, y: c.panY });
  }, [H, W, viewport]);

  useEffect(() => {
    if (followFitRef.current) {
      fit();
    }
  }, [fit]);

  const zoomAt = useCallback(
    (next: number, lx: number, ly: number) => {
      followFitRef.current = false;
      const z = clampNumber(next, Math.min(MIN_ZOOM, fitZoom), MAX_ZOOM);
      setPan((p) => {
        const ix = (lx - p.x) / zoom;
        const iy = (ly - p.y) / zoom;
        return { x: lx - ix * z, y: ly - iy * z };
      });
      setZoom(z);
    },
    [fitZoom, zoom]
  );

  const zoomBy = useCallback(
    (factor: number) => zoomAt(zoom * factor, viewport.w / 2, viewport.h / 2),
    [viewport, zoom, zoomAt]
  );

  const actualSize = useCallback(() => {
    followFitRef.current = false;
    const c = centerCanvasInViewport(viewport.w, viewport.h, W, H, 1);
    setZoom(1);
    setPan({ x: c.panX, y: c.panY });
  }, [H, W, viewport]);

  const toImage = useCallback(
    (clientX: number, clientY: number): { x: number; y: number; inside: boolean } => {
      const r = viewportRef.current?.getBoundingClientRect();
      const lx = clientX - (r?.left ?? 0);
      const ly = clientY - (r?.top ?? 0);
      const x = (lx - pan.x) / zoom;
      const y = (ly - pan.y) / zoom;
      return { x, y, inside: x >= 0 && y >= 0 && x < W && y < H };
    },
    [H, W, pan, zoom]
  );

  /* --------------------------- pending previews ---------------------------- */

  const drawPreview = useCallback(() => {
    const cv = previewRef.current;
    if (!cv) {
      return;
    }
    const dpr = window.devicePixelRatio || 1;
    const cw = Math.round(viewport.w * dpr);
    const ch = Math.round(viewport.h * dpr);
    if (cv.width !== cw || cv.height !== ch) {
      cv.width = cw;
      cv.height = ch;
    }
    const ctx = cv.getContext("2d");
    if (!ctx) {
      return;
    }
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, cw, ch);
    ctx.setTransform(dpr * zoom, 0, 0, dpr * zoom, dpr * pan.x, dpr * pan.y);
    const live = dragRef.current && "shape" in dragRef.current ? [dragRef.current.shape] : [];
    const hover = hoverRef.current;
    const poly = polyRef.current;
    if (poly && poly.points.length > 0) {
      // straight-line lasso in progress: the area so far, its corners and a guide to the pointer
      const pts = hover ? [...poly.points, [hover.x, hover.y] as [number, number]] : poly.points;
      ctx.globalAlpha = 0.25;
      ctx.fillStyle = poly.erase ? "#ffffff" : poly.colour;
      ctx.beginPath();
      pts.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
      ctx.closePath();
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.lineWidth = 1.5 / zoom;
      ctx.strokeStyle = "#111118";
      ctx.beginPath();
      poly.points.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
      ctx.stroke();
      if (hover) {
        const last = poly.points[poly.points.length - 1] ?? [hover.x, hover.y];
        ctx.setLineDash([6 / zoom, 4 / zoom]);
        ctx.beginPath();
        ctx.moveTo(last[0], last[1]);
        ctx.lineTo(hover.x, hover.y);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      poly.points.forEach(([x, y], i) => {
        ctx.fillStyle = i === 0 ? "#111118" : "#ffffff";
        ctx.beginPath();
        ctx.arc(x, y, (i === 0 ? 4.5 : 3) / zoom, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      });
    }
    const lastEnd = lastStrokeEndRef.current;
    if (
      hover?.shift &&
      lastEnd &&
      !dragRef.current &&
      (tool === "brush" || tool === "erase") &&
      lastEnd.erase === (tool === "erase")
    ) {
      // Shift held: where a straight stroke from the last one would go
      ctx.globalAlpha = 0.5;
      ctx.strokeStyle = tool === "erase" ? "#ffffff" : (activeColour ?? "#111118");
      ctx.lineCap = "round";
      ctx.lineWidth = Math.max(1, brushSize);
      ctx.beginPath();
      ctx.moveTo(lastEnd.x + 0.5, lastEnd.y + 0.5);
      ctx.lineTo(Math.floor(hover.x) + 0.5, Math.floor(hover.y) + 0.5);
      ctx.stroke();
      ctx.globalAlpha = 1;
    }
    for (const s of [...shapes, ...live]) {
      if (s.points.length === 0) {
        continue;
      }
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      if (s.kind === "stroke") {
        ctx.globalAlpha = s.smooth ? 0.35 : s.erase ? 0.9 : 0.85;
        ctx.strokeStyle = s.erase ? "#ffffff" : s.colour;
        ctx.fillStyle = ctx.strokeStyle;
        ctx.lineWidth = Math.max(1, s.size);
        const [x0, y0] = s.points[0] ?? [0, 0];
        ctx.beginPath();
        ctx.moveTo(x0 + 0.5, y0 + 0.5);
        for (const [x, y] of s.points.slice(1)) {
          ctx.lineTo(x + 0.5, y + 0.5);
        }
        if (s.points.length === 1) {
          ctx.arc(x0 + 0.5, y0 + 0.5, Math.max(0.5, s.size / 2), 0, Math.PI * 2);
          ctx.fill();
        } else {
          ctx.stroke();
        }
      } else if (s.kind === "lasso") {
        ctx.globalAlpha = 0.35;
        ctx.fillStyle = s.erase ? "#ffffff" : s.colour;
        ctx.beginPath();
        s.points.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
        ctx.closePath();
        ctx.fill();
        ctx.globalAlpha = 1;
        ctx.setLineDash([6 / zoom, 4 / zoom]);
        ctx.lineWidth = 1.5 / zoom;
        ctx.strokeStyle = "#111118";
        ctx.stroke();
        ctx.setLineDash([]);
      } else {
        const [x, y] = s.points[0] ?? [0, 0];
        ctx.globalAlpha = 0.9;
        ctx.strokeStyle = s.colour;
        ctx.lineWidth = 2.5 / zoom;
        ctx.beginPath();
        ctx.arc(x + 0.5, y + 0.5, 9 / zoom, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
    }
  }, [activeColour, brushSize, pan, shapes, tool, viewport, zoom]);

  // Also redraw when the straight-line lasso gains, loses or recolours its corners.
  useEffect(() => {
    drawPreview();
  }, [drawPreview, polyCorners, lassoMode, activeOrder]);

  const removeShape = useCallback((id: number) => {
    setShapes((prev) => prev.filter((s) => s.id !== id));
  }, []);

  /* --------------------------------- queue --------------------------------- */

  const pump = useCallback(async () => {
    if (runningRef.current) {
      return;
    }
    runningRef.current = true;
    try {
      while (queueRef.current.length > 0) {
        const item = queueRef.current[0];
        if (!item) {
          break;
        }
        try {
          let hist: EditHistoryState;
          if (item.kind !== "edit") {
            hist =
              item.kind === "undo"
                ? await undoPlateEdit(organizationId, jobId, setIdRef.current)
                : await redoPlateEdit(organizationId, jobId, setIdRef.current);
          } else {
            // Plate ids change when the first edit forks a draft: resolve by screen order.
            const byOrder = (o: number | null | undefined) =>
              o === null || o === undefined
                ? null
                : (platesRef.current.find((p) => p.sort_order === o)?.id ?? null);
            const params = { ...item.payload.parameters };
            if (item.targetOrder !== undefined) {
              params.target_plate_id = byOrder(item.targetOrder);
            }
            if (item.onlyOverOrder === "ground") {
              params.only_over_plate_id = "ground";
            } else if (item.onlyOverOrder !== undefined) {
              // Never fall back to "any ink": a screen that is gone stops the edit instead.
              const overId = byOrder(item.onlyOverOrder);
              if (!overId) {
                throw new Error("The screen to paint over no longer exists.");
              }
              params.only_over_plate_id = overId;
            }
            hist = await applyPlateEdit(organizationId, jobId, setIdRef.current, {
              ...item.payload,
              parameters: params,
              plate_id: byOrder(item.plateOrder),
            });
          }
          setIdRef.current = hist.separation_set.id;
          platesRef.current = [...hist.separation_set.plates].sort(
            (a, b) => a.sort_order - b.sort_order
          );
          setHistory(hist);
          onSetChanged(hist.separation_set);
          if (item.kind === "edit") {
            const last = hist.operations
              .filter((o) => !o.is_undone)
              .reduce<(typeof hist.operations)[number] | undefined>(
                (a, o) => (!a || o.sequence_number > a.sequence_number ? o : a),
                undefined
              );
            const changed = Number(last?.parameters_json?._changed_pixels ?? 0);
            const pct = changed / (W * H);
            setBigChange(
              pct >= LARGE_EDIT_FRACTION
                ? { text: String(last?.parameters_json?._summary ?? item.label), pct }
                : null
            );
          } else {
            setBigChange(null);
          }
          if (item.shape) {
            const compositeId = hist.separation_set.composite_preview_asset_id;
            awaitingRef.current.push({ shapeId: item.shape.id, compositeId });
            // never let a preview linger if the new image is slow or identical
            const sid = item.shape.id;
            setTimeout(() => removeShape(sid), 4000);
          }
        } catch (err) {
          if (item.shape) {
            removeShape(item.shape.id);
          }
          toast.error(errorText(err, `${item.label} didn't apply.`));
        }
        queueRef.current.shift();
        setQueuedKinds(queueRef.current.map((q) => q.kind));
      }
    } finally {
      runningRef.current = false;
    }
  }, [H, W, jobId, onSetChanged, organizationId, removeShape, toast]);

  const enqueue = useCallback(
    (item: QueueInput) => {
      if (!canEdit) {
        return;
      }
      const full = { ...item, id: nextIdRef.current++ } as QueueItem;
      queueRef.current.push(full);
      setQueuedKinds(queueRef.current.map((q) => q.kind));
      if (full.shape) {
        setShapes((prev) => [...prev, full.shape as PendingShape]);
      }
      void pump();
    },
    [canEdit, pump]
  );

  const onCompositeShown = useCallback(() => {
    const shownId = separationSet.composite_preview_asset_id;
    const done = awaitingRef.current.filter((a) => a.compositeId === shownId);
    if (done.length === 0) {
      return;
    }
    awaitingRef.current = awaitingRef.current.filter((a) => a.compositeId !== shownId);
    const ids = new Set(done.map((d) => d.shapeId));
    setShapes((prev) => prev.filter((s) => !ids.has(s.id)));
  }, [separationSet.composite_preview_asset_id]);

  /* ------------------------------- actions -------------------------------- */

  const undo = useCallback(() => {
    if (canUndo) {
      enqueue({ kind: "undo", label: "Undo" });
    }
  }, [canUndo, enqueue]);
  const redo = useCallback(() => {
    if (canRedo) {
      enqueue({ kind: "redo", label: "Redo" });
    }
  }, [canRedo, enqueue]);

  const toggleLock = useCallback(
    (plate: SeparationPlateItem) => {
      enqueue({
        kind: "edit",
        label: isLocked(plate) ? "Unlock" : "Lock",
        plateOrder: plate.sort_order,
        payload: { operation_type: "update_swatch", parameters: { locked: !isLocked(plate) } },
      });
    },
    [enqueue]
  );

  const runCleanup = useCallback(() => {
    if (!activePlate) {
      return;
    }
    enqueue({
      kind: "edit",
      label: "Clean specks",
      plateOrder: cleanupScope === "plate" ? activePlate.sort_order : null,
      payload: {
        operation_type: "cleanup",
        parameters: {
          scope: cleanupScope,
          min_area_px: cleanupArea * workScale * workScale,
          fill_holes: true,
        },
      },
    });
  }, [activePlate, cleanupArea, cleanupScope, enqueue, workScale]);

  const smoothStrength = Math.min(MAX_SMOOTH_STRENGTH, SMOOTH_LEVELS[smoothLevel] * workScale);

  /** Smooth the active screen's (or every screen's) outlines, under `points` or everywhere. */
  const runSmooth = useCallback(
    (stroke?: PendingShape) => {
      if (!activePlate) {
        return;
      }
      if (smoothScope === "plate" && isLocked(activePlate)) {
        toast.info(`${activePlate.name} is locked. Unlock it to smooth its edges.`);
        return;
      }
      enqueue({
        kind: "edit",
        label: "Smooth edges",
        plateOrder: smoothScope === "plate" ? activePlate.sort_order : null,
        payload: {
          operation_type: "smooth",
          parameters: {
            scope: smoothScope,
            strength: Math.round(smoothStrength * 100) / 100,
            keep_fine_detail: smoothKeepFine,
            ...(stroke ? { points: stroke.points, size: stroke.size } : {}),
          },
        },
        ...(stroke ? { shape: stroke } : {}),
      });
    },
    [activePlate, enqueue, smoothKeepFine, smoothScope, smoothStrength, toast]
  );

  const applyLineWeight = useCallback(() => {
    if (!activePlate) {
      return;
    }
    if (isLocked(activePlate)) {
      toast.info(`${activePlate.name} is locked. Unlock it to change its line weight.`);
      return;
    }
    const thicken = lineDir === "thicken";
    enqueue({
      kind: "edit",
      label: thicken ? "Thicken" : "Thin",
      plateOrder: activePlate.sort_order,
      ...onlyOverField(lineAgainst),
      payload: {
        operation_type: "morphology",
        parameters: { exclusive: true, amount_px: thicken ? lineAmount : -lineAmount },
      },
    });
  }, [activePlate, enqueue, lineAgainst, lineAmount, lineDir, toast]);

  // The server clamps vertices to the canvas but rejects ones far outside it: clamp here so
  // strokes and lassos that run past the artwork edge still apply up to the edge.
  const clampPt = useCallback(
    ([x, y]: [number, number]): [number, number] => [
      clampNumber(Math.round(x), 0, W - 1),
      clampNumber(Math.round(y), 0, H - 1),
    ],
    [H, W]
  );

  const commitLasso = useCallback(
    (shape: PendingShape) => {
      if (!activePlate) {
        return;
      }
      const poly = simplifyStrokePoints(shape.points.map(clampPt), 1, 4000);
      if (poly.length < 3) {
        drawPreview();
        return;
      }
      enqueue({
        kind: "edit",
        label: shape.erase ? "Lasso clear" : "Lasso fill",
        plateOrder: activePlate.sort_order,
        ...(shape.erase ? {} : onlyOverField(paintOver)),
        payload: {
          operation_type: "lasso",
          parameters: { points: poly, mode: shape.erase ? "erase" : "add" },
        },
        shape: { ...shape, points: poly },
      });
    },
    [activePlate, clampPt, drawPreview, enqueue, paintOver]
  );

  const cancelPolygon = useCallback(() => {
    if (polyRef.current) {
      polyRef.current = null;
      setPolyCorners(0);
      drawPreview();
    }
  }, [drawPreview]);

  const finishPolygon = useCallback(() => {
    const shape = polyRef.current;
    polyRef.current = null;
    setPolyCorners(0);
    if (shape) {
      commitLasso(shape);
    }
    drawPreview();
  }, [commitLasso, drawPreview]);

  // A half-placed straight-line lasso never carries over to another tool or screen (panning
  // and zooming keep it); switching give / clear applies to it.
  useEffect(() => {
    if (polyRef.current) {
      polyRef.current = null;
      setPolyCorners(0);
    }
  }, [activeOrder, lassoShape, tool]);
  useEffect(() => {
    if (polyRef.current) {
      polyRef.current.erase = lassoMode === "erase";
    }
  }, [lassoMode]);

  const pickAt = useCallback(
    (x: number, y: number) => {
      const img = compositeImgRef.current;
      if (!img || !img.complete || img.naturalWidth === 0) {
        return;
      }
      const sx = Math.floor((x / W) * img.naturalWidth);
      const sy = Math.floor((y / H) * img.naturalHeight);
      const cv = document.createElement("canvas");
      cv.width = 1;
      cv.height = 1;
      const ctx = cv.getContext("2d", { willReadFrequently: true });
      if (!ctx) {
        return;
      }
      ctx.drawImage(img, sx, sy, 1, 1, 0, 0, 1, 1);
      const [r = 0, g = 0, b = 0, a = 0] = Array.from(ctx.getImageData(0, 0, 1, 1).data);
      if (a < 128) {
        toast.info("No screen prints there (bare fabric).");
        return;
      }
      let best: SeparationPlateItem | undefined;
      let bestD = Infinity;
      for (const p of platesRef.current) {
        const [pr, pg, pb] = hexToRgb(p.colour_hex);
        const d = (pr - r) ** 2 + (pg - g) ** 2 + (pb - b) ** 2;
        if (d < bestD) {
          bestD = d;
          best = p;
        }
      }
      if (best) {
        setActiveOrder(best.sort_order);
        toast.info(`Active screen: ${best.name}`);
      }
    },
    [H, W, toast]
  );

  const saveDraft = useCallback(async (): Promise<boolean> => {
    if (!hasEdits) {
      return true;
    }
    setFinalBusy("save");
    try {
      while (queueRef.current.length > 0 || runningRef.current) {
        await new Promise((r) => setTimeout(r, 120));
      }
      const hist = await saveSeparationRevision(organizationId, jobId, setIdRef.current, {
        notes: "Retouched in the Studio editor",
      });
      setHistory(hist);
      onSaved(hist.separation_set);
      toast.success(`Saved as revision ${hist.separation_set.revision_number ?? ""}`.trim());
      return true;
    } catch (err) {
      toast.error(errorText(err, "Couldn't save your edits."));
      return false;
    } finally {
      setFinalBusy(null);
    }
  }, [hasEdits, jobId, onSaved, organizationId, toast]);

  const discardDraft = useCallback(
    async (quiet = false) => {
      setFinalBusy("discard");
      try {
        while (queueRef.current.length > 0 || runningRef.current) {
          await new Promise((r) => setTimeout(r, 120));
        }
        const state = await discardSeparationDraft(organizationId, jobId, setIdRef.current);
        onDraftDiscarded(state);
        if (!quiet) {
          toast.info("Edits discarded.");
        }
        onClose();
      } catch (err) {
        toast.error(errorText(err, "Couldn't discard the edits."));
      } finally {
        setFinalBusy(null);
      }
    },
    [jobId, onClose, onDraftDiscarded, organizationId, toast]
  );

  const requestClose = useCallback(() => {
    if (hasEdits || queued > 0) {
      setConfirmLeave(true);
      return;
    }
    if (dirty) {
      void discardDraft(true);
      return;
    }
    onClose();
  }, [dirty, discardDraft, hasEdits, onClose, queued]);

  /* ------------------------------ keyboard -------------------------------- */

  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (isTypingTarget(e.target)) {
        return;
      }
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (mod && k === "z") {
        e.preventDefault();
        if (e.shiftKey) {
          redo();
        } else {
          undo();
        }
        return;
      }
      if (mod && k === "y") {
        e.preventDefault();
        redo();
        return;
      }
      if (mod && k === "s") {
        e.preventDefault();
        void saveDraft();
        return;
      }
      if (mod) {
        return;
      }
      if (e.code === "Space") {
        e.preventDefault();
        setSpaceDown(true);
        return;
      }
      if (k === "shift") {
        if (hoverRef.current && !hoverRef.current.shift) {
          hoverRef.current = { ...hoverRef.current, shift: true };
          drawPreview();
        }
        return;
      }
      const t = TOOLS.find((x) => x.key.toLowerCase() === k);
      if (t) {
        setTool(t.id);
        return;
      }
      if (k === "[") {
        setBrushSize((s) => Math.max(1, Math.round(s > 10 ? s * 0.8 : s - 1)));
      } else if (k === "]") {
        setBrushSize((s) => Math.min(maxBrushPx, Math.round(s >= 10 ? s * 1.25 : s + 1)));
      } else if (k === "=" || k === "+") {
        zoomBy(1.25);
      } else if (k === "-" || k === "_") {
        zoomBy(0.8);
      } else if (k === "0" || k === "f") {
        fit();
      } else if (k === "1") {
        actualSize();
      } else if (k === "c") {
        setCompare((v) => !v);
      } else if (k === "x") {
        setLassoMode((m) => (m === "add" ? "erase" : "add"));
      } else if (k === "enter" && polyRef.current) {
        e.preventDefault();
        finishPolygon();
      } else if (k === "backspace" && polyRef.current) {
        e.preventDefault();
        polyRef.current.points.pop();
        if (polyRef.current.points.length === 0) {
          cancelPolygon();
        } else {
          setPolyCorners(polyRef.current.points.length);
        }
      } else if (k === "escape") {
        if (dragRef.current && "shape" in dragRef.current) {
          dragRef.current = null;
          drawPreview();
        }
        cancelPolygon();
      }
    };
    const up = (e: KeyboardEvent) => {
      if (e.code === "Space") {
        setSpaceDown(false);
      }
      if (e.key === "Shift" && hoverRef.current?.shift) {
        hoverRef.current = { ...hoverRef.current, shift: false };
        drawPreview();
      }
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [
    actualSize,
    cancelPolygon,
    drawPreview,
    finishPolygon,
    fit,
    maxBrushPx,
    redo,
    saveDraft,
    undo,
    zoomBy,
  ]);

  /* ------------------------------- pointer -------------------------------- */

  const panning = tool === "pan" || spaceDown;
  const paints = !panning && (tool === "brush" || tool === "erase" || tool === "smooth");

  const moveCursor = useCallback(
    (clientX: number, clientY: number, show: boolean) => {
      const el = cursorRef.current;
      const r = viewportRef.current?.getBoundingClientRect();
      if (!el || !r) {
        return;
      }
      if (!show || !paints) {
        el.style.opacity = "0";
        return;
      }
      const d = Math.max(4, brushSize * zoom);
      el.style.opacity = "1";
      el.style.width = `${d}px`;
      el.style.height = `${d}px`;
      el.style.transform = `translate(${clientX - r.left - d / 2}px, ${clientY - r.top - d / 2}px)`;
    },
    [brushSize, paints, zoom]
  );

  function onPointerDown(e: ReactPointerEvent<HTMLDivElement>) {
    if (!activePlate) {
      return;
    }
    const target = e.currentTarget;
    const pt = toImage(e.clientX, e.clientY);
    if (e.button === 1 || panning) {
      target.setPointerCapture(e.pointerId);
      dragRef.current = { kind: "pan", sx: e.clientX, sy: e.clientY, px: pan.x, py: pan.y };
      return;
    }
    if (e.button !== 0 || !canEdit) {
      return;
    }
    if (tool === "pick" || (e.altKey && tool !== "lasso")) {
      if (pt.inside) {
        pickAt(pt.x, pt.y);
      }
      return;
    }
    const colour = activePlate.colour_hex;
    if (tool === "brush" || tool === "erase") {
      if (isLocked(activePlate)) {
        toast.info(`${activePlate.name} is locked. Unlock it to paint.`);
        return;
      }
      target.setPointerCapture(e.pointerId);
      const here: [number, number] = [Math.floor(pt.x), Math.floor(pt.y)];
      const from = lastStrokeEndRef.current;
      // Shift+click: a straight stroke from where the last one of the same kind ended.
      const straight = e.shiftKey && from && from.erase === (tool === "erase");
      dragRef.current = {
        kind: "stroke",
        shape: {
          id: nextIdRef.current++,
          kind: "stroke",
          points: straight ? [[from.x, from.y], here] : [here],
          size: brushSize,
          colour,
          erase: tool === "erase",
        },
      };
      drawPreview();
      return;
    }
    if (tool === "smooth") {
      if (smoothScope === "plate" && isLocked(activePlate)) {
        toast.info(`${activePlate.name} is locked. Unlock it to smooth its edges.`);
        return;
      }
      target.setPointerCapture(e.pointerId);
      dragRef.current = {
        kind: "stroke",
        shape: {
          id: nextIdRef.current++,
          kind: "stroke",
          points: [[Math.floor(pt.x), Math.floor(pt.y)]],
          size: brushSize,
          colour: "#5b8def",
          erase: false,
          smooth: true,
        },
      };
      drawPreview();
      return;
    }
    if (tool === "lasso") {
      if (isLocked(activePlate)) {
        toast.info(`${activePlate.name} is locked. Unlock it to edit.`);
        return;
      }
      if (lassoShape === "polygon") {
        // Straight-line lasso: each click adds a corner; clicking the first corner closes it.
        const p: [number, number] = [pt.x, pt.y];
        const cur = polyRef.current;
        if (!cur) {
          polyRef.current = {
            id: nextIdRef.current++,
            kind: "lasso",
            points: [p],
            size: 1,
            colour,
            erase: lassoMode === "erase" || e.altKey,
          };
          setPolyCorners(1);
          return;
        }
        const first = cur.points[0];
        const last = cur.points[cur.points.length - 1];
        if (
          first &&
          cur.points.length >= 3 &&
          Math.hypot(p[0] - first[0], p[1] - first[1]) * zoom <= 8
        ) {
          finishPolygon();
          return;
        }
        // a double-click lands twice on one spot: keep a single corner there
        if (!last || Math.hypot(p[0] - last[0], p[1] - last[1]) * zoom >= 3) {
          cur.points.push(p);
          setPolyCorners(cur.points.length);
        }
        return;
      }
      target.setPointerCapture(e.pointerId);
      dragRef.current = {
        kind: "lasso",
        shape: {
          id: nextIdRef.current++,
          kind: "lasso",
          points: [[pt.x, pt.y]],
          size: 1,
          colour,
          erase: lassoMode === "erase" || e.altKey,
        },
        // rectangle / ellipse: dragged out from this corner
        ...(lassoShape === "rect" || lassoShape === "ellipse"
          ? { anchor: [pt.x, pt.y] as [number, number] }
          : {}),
      };
      return;
    }
    if (tool === "bucket" && pt.inside) {
      if (isLocked(activePlate)) {
        toast.info(`${activePlate.name} is locked. Unlock it to fill.`);
        return;
      }
      const x = Math.floor(pt.x);
      const y = Math.floor(pt.y);
      enqueue({
        kind: "edit",
        label: "Fill area",
        plateOrder: null,
        targetOrder: activePlate.sort_order,
        payload: {
          operation_type: "recolour_region",
          parameters: { seed_x: x, seed_y: y, connectivity: 4 },
        },
        shape: {
          id: nextIdRef.current++,
          kind: "dot",
          points: [[x, y]],
          size: 1,
          colour,
          erase: false,
        },
      });
    }
  }

  function onPointerMove(e: ReactPointerEvent<HTMLDivElement>) {
    moveCursor(e.clientX, e.clientY, true);
    const drag = dragRef.current;
    if (!drag) {
      const hp = toImage(e.clientX, e.clientY);
      const hadShift = hoverRef.current?.shift ?? false;
      hoverRef.current = { x: hp.x, y: hp.y, shift: e.shiftKey };
      if (polyRef.current || (lastStrokeEndRef.current && paints && (e.shiftKey || hadShift))) {
        drawPreview();
      }
      return;
    }
    if (drag.kind === "pan") {
      followFitRef.current = false;
      setPan({ x: drag.px + (e.clientX - drag.sx), y: drag.py + (e.clientY - drag.sy) });
      return;
    }
    if (drag.kind === "split") {
      const r = viewportRef.current?.getBoundingClientRect();
      const lx = e.clientX - (r?.left ?? 0);
      setCompareX(clampNumber((lx - pan.x) / (W * zoom), 0, 1));
      return;
    }
    const pt = toImage(e.clientX, e.clientY);
    if (
      drag.kind === "lasso" &&
      drag.anchor &&
      (lassoShape === "rect" || lassoShape === "ellipse")
    ) {
      const poly = boxSelectionPolygon(drag.anchor, [pt.x, pt.y], lassoShape, e.shiftKey);
      drag.shape.points = poly.length > 0 ? poly : [drag.anchor];
      drawPreview();
      return;
    }
    const pts = drag.shape.points;
    const last = pts[pts.length - 1];
    const minStep = drag.kind === "stroke" ? Math.max(0.5, drag.shape.size / 6) : 1.5 / zoom;
    if (!last || Math.hypot(pt.x - last[0], pt.y - last[1]) >= minStep) {
      pts.push(drag.kind === "stroke" ? [Math.floor(pt.x), Math.floor(pt.y)] : [pt.x, pt.y]);
      drawPreview();
    }
  }

  function onPointerUp(e: ReactPointerEvent<HTMLDivElement>) {
    const drag = dragRef.current;
    dragRef.current = null;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    if (!drag || !activePlate || drag.kind === "pan" || drag.kind === "split") {
      return;
    }
    const shape = drag.shape;
    if (drag.kind === "stroke") {
      const r = shape.size / 2;
      const touches = shape.points.some(([x, y]) => x >= -r && y >= -r && x < W + r && y < H + r);
      if (!touches) {
        drawPreview();
        return;
      }
      if (shape.smooth) {
        const points = simplifyStrokePoints(shape.points.map(clampPt), 0.75, 4000);
        runSmooth({ ...shape, points });
        return;
      }
      const end = shape.points[shape.points.length - 1];
      if (end) {
        lastStrokeEndRef.current = { x: end[0], y: end[1], erase: shape.erase };
      }
      const points = simplifyStrokePoints(shape.points.map(clampPt), 0.75, 4000);
      enqueue({
        kind: "edit",
        label: shape.erase ? "Erase" : "Paint",
        plateOrder: activePlate.sort_order,
        ...(shape.erase ? {} : onlyOverField(paintOver)),
        payload: {
          operation_type: shape.erase ? "erase" : "brush",
          parameters: { points, size: shape.size, exclusive: true },
        },
        shape: { ...shape, points },
      });
      return;
    }
    commitLasso(shape);
  }

  function onDoubleClick() {
    if (tool === "lasso" && lassoShape === "polygon" && polyRef.current) {
      finishPolygon();
    }
  }

  function onWheel(e: ReactWheelEvent<HTMLDivElement>) {
    const r = viewportRef.current?.getBoundingClientRect();
    const lx = e.clientX - (r?.left ?? 0);
    const ly = e.clientY - (r?.top ?? 0);
    if (
      e.ctrlKey ||
      e.metaKey ||
      (Math.abs(e.deltaY) >= 40 && !e.shiftKey && e.deltaMode === 0 && Math.abs(e.deltaX) < 1)
    ) {
      // mouse wheel or pinch: zoom at the pointer
      const factor = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018));
      zoomAt(zoom * factor, lx, ly);
    } else {
      followFitRef.current = false;
      setPan((p) => ({ x: p.x - e.deltaX, y: p.y - e.deltaY }));
    }
  }

  // passive: false so the page never scrolls under the canvas
  useEffect(() => {
    const el = viewportRef.current;
    if (!el) {
      return;
    }
    const stop = (e: WheelEvent) => e.preventDefault();
    el.addEventListener("wheel", stop, { passive: false });
    return () => el.removeEventListener("wheel", stop);
  }, []);

  /* -------------------------------- render -------------------------------- */

  // Pixel-exact only when zoomed in far enough to edit single pixels; below that, smooth scaling
  // shows the shapes as the enlarged print files will be, not as blocky steps.
  const pixelated = zoom >= PIXEL_VIEW_ZOOM;
  const compositeUrl = getSeparationCompositeUrl(
    organizationId,
    jobId,
    separationSet.id,
    separationSet.composite_preview_asset_id
  );
  const activeUrl =
    activePlate && view !== "all"
      ? getSeparationPlateMaskUrl(
          organizationId,
          jobId,
          separationSet.id,
          activePlate.id,
          view === "film" ? "mask" : "tinted",
          activePlate.mask_asset_id
        )
      : null;
  const sourceUrl =
    compare && sourceAssetId ? getAssetPreviewUrl(organizationId, jobId, sourceAssetId) : null;
  const cursorStyle =
    dragRef.current?.kind === "pan"
      ? "grabbing"
      : panning
        ? "grab"
        : tool === "pick"
          ? "copy"
          : paints
            ? "none"
            : "crosshair";
  const toolMeta = TOOLS.find((t) => t.id === tool);
  const activeName = activePlate?.name ?? "this screen";
  const toolHint: Record<EditorTool, string> = {
    pan: toolMeta?.hint ?? "",
    brush:
      paintOver === "any"
        ? `Paints ${activeName}. Painted pixels leave every other screen, so nothing ever prints twice.`
        : `Paints ${activeName} only where ${plateLabel(paintOver)} is now. Every other pixel stays as it is, so you can paint right up to an edge.`,
    erase: `Removes ${activeName} ink. The pixel shows bare fabric.`,
    bucket: `Click an area: the whole connected area, whichever screen it was on, goes to ${activeName}.`,
    lasso:
      (lassoShape === "polygon"
        ? "Click to place corners of a straight-edged outline. "
        : lassoShape === "rect"
          ? "Drag a rectangle (Shift for a square). "
          : lassoShape === "ellipse"
            ? "Drag an ellipse (Shift for a circle). "
            : "Draw around an area. ") +
      (lassoMode === "add"
        ? `It goes to ${activeName}${paintOver === "any" ? "" : ` (only where ${plateLabel(paintOver)} is now)`}.`
        : `${activeName} is cleared inside it.`) +
      " X switches mode.",
    lineweight:
      `${lineDir === "thicken" ? "Thickens" : "Thins"} every outline of ${activeName} by ${lineAmount} px` +
      (lineAgainst === "any" ? "" : `, only where it meets ${plateLabel(lineAgainst)}`) +
      (lineDir === "thicken"
        ? ". The neighbouring screens give up those pixels, so nothing overlaps."
        : ". The edge goes to the screen next to it, so no gap opens, and the centre of every line stays.") +
      " Locked screens never change.",
    smooth:
      `Brush over jagged or stair-stepped edges of ${smoothScope === "plate" ? activeName : "any screen"} to smooth them into clean curves, or use the button below for the whole ` +
      (smoothScope === "plate" ? "screen." : "design.") +
      " Pixels only move between the screens that meet at the edge, so nothing overlaps." +
      (smoothKeepFine ? " Hairlines, dots and fine rules are kept exactly." : "") +
      " Locked screens never change.",
    pick: "Click the design to make the screen that prints there active. Alt+click works with any tool.",
    cleanup:
      "Removes specks and fills pinholes smaller than the size below. Small accents you lock are kept.",
  };
  const ops = (history?.operations ?? [])
    .filter((o) => !o.is_undone)
    .slice(-8)
    .reverse();

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      {/* ------------------------------ canvas ------------------------------ */}
      <div className="relative flex min-h-[55vh] min-w-0 flex-1 lg:min-h-0">
        <div className="z-10 flex w-14 shrink-0 flex-col items-center gap-1 border-r border-border-subtle bg-surface py-3">
          {TOOLS.map((t) => (
            <ToolButton
              key={t.id}
              label={t.label}
              shortcut={t.key}
              hint={t.hint}
              active={tool === t.id}
              disabled={!canEdit && t.id !== "pan"}
              onClick={() => setTool(t.id)}
            >
              {t.icon}
            </ToolButton>
          ))}
          <span className="my-2 h-px w-7 bg-border-subtle" />
          <ToolButton
            label="Undo"
            shortcut={`${MOD_KEY}Z`}
            hint="Step back one edit."
            onClick={undo}
            disabled={!canUndo}
          >
            <UndoIcon className="h-[18px] w-[18px]" />
          </ToolButton>
          <ToolButton
            label="Redo"
            shortcut={`${MOD_KEY}Shift+Z`}
            hint="Bring back the edit you undid."
            onClick={redo}
            disabled={!canRedo}
          >
            <RedoIcon className="h-[18px] w-[18px]" />
          </ToolButton>
        </div>

        <div
          ref={viewportRef}
          role="application"
          aria-label="Screen editor canvas"
          className="ts-stage relative min-w-0 flex-1 touch-none select-none overflow-hidden"
          style={{ cursor: cursorStyle }}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onPointerLeave={(e) => {
            moveCursor(e.clientX, e.clientY, false);
            if (hoverRef.current) {
              hoverRef.current = null;
              drawPreview();
            }
          }}
          onDoubleClick={onDoubleClick}
          onWheel={onWheel}
          onContextMenu={(e) => e.preventDefault()}
        >
          <div
            className="absolute left-0 top-0 origin-top-left bg-white shadow-lift ring-1 ring-black/5"
            style={{
              width: W,
              height: H,
              transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
            }}
          >
            <StageImage
              url={compositeUrl}
              pixelated={pixelated}
              onShown={onCompositeShown}
              imgRef={(el) => {
                compositeImgRef.current = el;
              }}
              className={cn(view === "focus" && "opacity-25", view === "film" && "opacity-0")}
            />
            {activeUrl && (
              <StageImage
                url={activeUrl}
                pixelated={pixelated}
                className={view === "film" ? "invert" : undefined}
              />
            )}
            {sourceUrl && (
              <div
                className="pointer-events-none absolute inset-0"
                style={{ clipPath: `inset(0 ${(1 - compareX) * 100}% 0 0)` }}
              >
                <StageImage url={sourceUrl} pixelated={pixelated} />
              </div>
            )}
          </div>

          <canvas ref={previewRef} className="pointer-events-none absolute inset-0 h-full w-full" />
          <div
            ref={cursorRef}
            aria-hidden="true"
            className="pointer-events-none absolute left-0 top-0 rounded-full border border-white opacity-0 shadow-[0_0_0_1px_rgba(0,0,0,0.75)]"
          />

          {sourceUrl && (
            <div
              className="absolute bottom-0 top-0 z-10 w-6 -translate-x-1/2 cursor-ew-resize"
              style={{ left: pan.x + compareX * W * zoom }}
              onPointerDown={(e) => {
                e.stopPropagation();
                e.currentTarget.parentElement?.setPointerCapture(e.pointerId);
                dragRef.current = { kind: "split" };
              }}
            >
              <span className="absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 bg-white shadow-[0_0_0_1px_rgba(0,0,0,0.35)]" />
              <span className="absolute left-1/2 top-1/2 inline-flex h-8 w-8 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-white text-ink shadow-lift">
                <CompareIcon className="h-4 w-4" />
              </span>
              <span className="absolute left-1/2 top-3 -translate-x-[calc(100%+10px)] whitespace-nowrap rounded-full bg-ink/80 px-2 py-0.5 text-[11px] font-medium text-white">
                Original
              </span>
              <span className="absolute left-1/2 top-3 translate-x-[10px] whitespace-nowrap rounded-full bg-ink/80 px-2 py-0.5 text-[11px] font-medium text-white">
                Screens
              </span>
            </div>
          )}

          {/* top: view controls */}
          <div className="pointer-events-none absolute inset-x-0 top-3 z-20 flex flex-wrap items-start justify-between gap-2 px-3">
            <div className="pointer-events-auto flex items-center gap-2">
              <div
                role="radiogroup"
                aria-label="View"
                className="flex rounded-full border border-border bg-surface/95 p-1 shadow-panel backdrop-blur"
              >
                {(
                  [
                    ["all", "All screens", "Every screen in its ink colour, as it will print."],
                    ["focus", "Focus", "The active screen in colour, the others faded."],
                    ["film", "Film", "The active screen as black film, as the engraver sees it."],
                  ] as const
                ).map(([id, label, help]) => (
                  <button
                    key={id}
                    type="button"
                    role="radio"
                    aria-checked={view === id}
                    {...tip(help, { side: "bottom" })}
                    onClick={() => setView(id)}
                    className={cn(
                      "rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                      view === id ? "bg-ink text-white" : "text-ink-secondary hover:bg-subtle"
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {sourceAssetId && (
                <button
                  type="button"
                  aria-pressed={compare}
                  onClick={() => setCompare((v) => !v)}
                  {...tip("Split view with the original artwork. Drag the divider to compare.", {
                    title: "Compare",
                    kbd: "C",
                    side: "bottom",
                  })}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium shadow-panel backdrop-blur transition-colors",
                    compare
                      ? "border-ink bg-ink text-white"
                      : "border-border bg-surface/95 text-ink-secondary hover:bg-subtle"
                  )}
                >
                  <CompareIcon className="h-3.5 w-3.5" />
                  Compare
                </button>
              )}
            </div>
            <div className="pointer-events-auto flex items-center gap-2">
              <span
                aria-live="polite"
                {...tip(
                  "Edits apply to a draft as you work. Save them as a new revision when you're done.",
                  { side: "bottom" }
                )}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium shadow-panel backdrop-blur",
                  queued > 0
                    ? "border-accent-border bg-accent-soft text-accent-text"
                    : "border-border bg-surface/95 text-muted"
                )}
              >
                {queued > 0 ? (
                  <>
                    <span className="h-3 w-3 animate-spin rounded-full border-2 border-accent-soft border-t-accent" />
                    Applying {queued}…
                  </>
                ) : hasEdits ? (
                  `${unsavedCount} unsaved edit${unsavedCount === 1 ? "" : "s"}`
                ) : dirty ? (
                  "No changes"
                ) : (
                  <>
                    <CheckIcon className="h-3 w-3" /> Saved
                  </>
                )}
              </span>
            </div>
          </div>

          {bigChange && (
            <div
              role="status"
              className="absolute bottom-3 left-3 z-20 flex max-w-[min(32rem,calc(100%-12rem))] items-center gap-2.5 rounded-xl border border-status-warningBorder bg-surface/95 py-1.5 pl-3 pr-1.5 shadow-panel backdrop-blur"
            >
              <AlertTriangleIcon className="h-4 w-4 shrink-0 text-status-warningText" />
              <span className="min-w-0 text-xs text-ink">
                <span className="font-semibold">Large change:</span> {bigChange.text} (
                {Math.round(bigChange.pct * 100)}% of the design)
              </span>
              <Button
                size="sm"
                variant="outline"
                disabled={!canUndo}
                onClick={() => {
                  setBigChange(null);
                  undo();
                }}
              >
                Undo
              </Button>
              <button
                type="button"
                aria-label="Keep this change"
                {...tip("Keep this change and hide this message.")}
                onClick={() => setBigChange(null)}
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-subtle hover:text-ink"
              >
                <CloseIcon className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {/* bottom: zoom */}
          <div className="pointer-events-none absolute bottom-3 right-3 z-20 flex items-center gap-2">
            <div className="pointer-events-auto flex items-center rounded-full border border-border bg-surface/95 p-1 shadow-panel backdrop-blur">
              <button
                type="button"
                aria-label="Zoom out"
                {...tip("Zoom out", { kbd: "−" })}
                onClick={() => zoomBy(0.8)}
                className="inline-flex h-8 w-8 items-center justify-center rounded-full text-ink-secondary hover:bg-subtle"
              >
                <ZoomOutIcon className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={actualSize}
                aria-label={`Zoom ${Math.round(zoom * 100)}%. Show actual pixels`}
                {...tip("Show actual pixels (100%)", { kbd: "1" })}
                className="h-8 min-w-[3.5rem] rounded-full px-2 text-xs font-medium tabular-nums text-ink-secondary hover:bg-subtle"
              >
                {Math.round(zoom * 100)}%
              </button>
              <button
                type="button"
                aria-label="Zoom in"
                {...tip("Zoom in", { kbd: "+" })}
                onClick={() => zoomBy(1.25)}
                className="inline-flex h-8 w-8 items-center justify-center rounded-full text-ink-secondary hover:bg-subtle"
              >
                <ZoomInIcon className="h-4 w-4" />
              </button>
              <button
                type="button"
                aria-label="Fit to screen"
                {...tip("Fit the whole design in the window", { kbd: "0" })}
                onClick={fit}
                className="inline-flex h-8 w-8 items-center justify-center rounded-full text-ink-secondary hover:bg-subtle"
              >
                <MaximizeIcon className="h-4 w-4" />
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* ------------------------------ panel ------------------------------ */}
      <aside className="flex w-full shrink-0 flex-col border-t border-border-subtle bg-surface lg:w-[360px] lg:border-l lg:border-t-0">
        <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-5 py-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold tracking-tight text-ink">Retouch screens</h2>
              <p className="text-xs text-muted">Edits stay in a draft until you save them.</p>
            </div>
            <Button
              variant="ghost"
              size="sm"
              onClick={requestClose}
              {...tip(
                "Close the editor. If you have unsaved edits, you choose to save or discard."
              )}
            >
              Done
            </Button>
          </div>

          {confirmLeave && (
            <div
              role="alertdialog"
              aria-label="Unsaved edits"
              className="space-y-3 rounded-xl border border-status-warningBorder bg-status-warningBg p-3.5"
            >
              <p className="text-sm font-medium text-status-warningText">
                You have unsaved edits. Save them as a new revision?
              </p>
              <div className="flex flex-wrap gap-2">
                <Button
                  size="sm"
                  variant="primary"
                  loading={finalBusy === "save"}
                  onClick={() => {
                    void saveDraft().then((ok) => ok && onClose());
                  }}
                  {...tip("Keep your edits as a new revision and close the editor.")}
                >
                  Save &amp; close
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  loading={finalBusy === "discard"}
                  onClick={() => void discardDraft()}
                  {...tip("Throw the edits away. The screens go back to the last saved revision.")}
                >
                  Discard edits
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirmLeave(false)}>
                  Keep editing
                </Button>
              </div>
            </div>
          )}

          <section
            aria-label="Tool options"
            className="space-y-3 rounded-xl border border-border-subtle bg-subtle/40 p-3.5"
          >
            <p className="flex items-center gap-2 text-sm font-semibold text-ink">
              {toolMeta?.icon}
              {toolMeta?.label}
              <kbd className="ml-auto rounded border border-border bg-surface px-1.5 text-[10px] font-medium text-muted">
                {toolMeta?.key}
              </kbd>
            </p>
            <p className="text-xs leading-relaxed text-muted">{toolHint[tool]}</p>
            {(tool === "brush" || tool === "erase" || tool === "smooth") && (
              <label className="block space-y-1.5">
                <span className="flex justify-between text-xs font-medium text-ink-secondary">
                  Brush size <span className="tabular-nums text-ink">{brushSize} px</span>
                </span>
                <input
                  type="range"
                  min={1}
                  max={maxBrushPx}
                  value={brushSize}
                  onChange={(e) => setBrushSize(Number(e.target.value))}
                  style={
                    {
                      "--attr-min": 1,
                      "--attr-max": maxBrushPx,
                      "--control-value": brushSize,
                    } as CSSProperties
                  }
                  className="ts-range"
                  aria-label="Brush size"
                />
                <span className="block text-[11px] text-muted">
                  Width of the stroke in screen pixels
                  {workScale > 1 ? ` (${Math.round(brushSize / workScale)} artwork px)` : ""}. [ and
                  ] change it. Shift+click draws a straight line from the last stroke.
                </span>
              </label>
            )}
            {tool === "brush" && (
              <PaintOverSelect
                label="Paint over"
                anyLabel="Any ink or bare fabric"
                help="Limit painting to one screen's pixels (or bare fabric), so you can paint right up to an edge without touching the other inks."
                value={paintOver}
                onChange={setPaintOver}
                plates={plates}
                activeOrder={activePlate?.sort_order}
              />
            )}
            {tool === "lasso" && (
              <div
                role="radiogroup"
                aria-label="Lasso mode"
                className="flex rounded-lg border border-border bg-surface p-0.5"
              >
                {(
                  [
                    [
                      "add",
                      "Give to screen",
                      "Everything inside the outline goes to the active screen.",
                    ],
                    [
                      "erase",
                      "Clear screen",
                      "The active screen's ink is removed inside the outline.",
                    ],
                  ] as const
                ).map(([id, label, help]) => (
                  <button
                    key={id}
                    type="button"
                    role="radio"
                    aria-checked={lassoMode === id}
                    {...tip(help, { kbd: "X" })}
                    onClick={() => setLassoMode(id)}
                    className={cn(
                      "flex-1 rounded-md px-2 py-1.5 text-xs font-medium",
                      lassoMode === id ? "bg-ink text-white" : "text-ink-secondary hover:bg-subtle"
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
            {tool === "lasso" && (
              <Segmented
                label="Lasso shape"
                value={lassoShape}
                onChange={setLassoShape}
                options={[
                  {
                    id: "free",
                    label: "Freehand",
                    help: "Drag around the area.",
                    icon: <LassoIcon className="h-3.5 w-3.5" />,
                  },
                  {
                    id: "polygon",
                    label: "Straight lines",
                    help: "Click corner by corner for exact straight edges. Click the first corner, double-click or press Enter to finish.",
                    icon: <PolygonIcon className="h-3.5 w-3.5" />,
                  },
                  {
                    id: "rect",
                    label: "Rectangle",
                    help: "Drag a rectangle. Hold Shift for a square.",
                    icon: <RectangleSelectIcon className="h-3.5 w-3.5" />,
                  },
                  {
                    id: "ellipse",
                    label: "Ellipse",
                    help: "Drag an ellipse. Hold Shift for a circle.",
                    icon: <EllipseSelectIcon className="h-3.5 w-3.5" />,
                  },
                ]}
              />
            )}
            {tool === "lasso" && lassoShape === "polygon" && (
              <div className="space-y-2">
                <p className="text-[11px] leading-relaxed text-muted">
                  {polyCorners === 0
                    ? "Click to place the first corner."
                    : `${polyCorners} corner${polyCorners === 1 ? "" : "s"}. Click the first corner, double-click or press Enter to finish. Backspace removes the last corner, Esc cancels.`}
                </p>
                {polyCorners > 0 && (
                  <div className="flex gap-2">
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={polyCorners < 3}
                      onClick={finishPolygon}
                      {...tip("Close the outline and apply it.", { kbd: "Enter" })}
                    >
                      Finish
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={cancelPolygon}
                      {...tip("Throw the outline away.", { kbd: "Esc" })}
                    >
                      Cancel
                    </Button>
                  </div>
                )}
              </div>
            )}
            {tool === "lasso" && lassoMode === "add" && (
              <PaintOverSelect
                label="Fill over"
                anyLabel="Any ink or bare fabric"
                help="Limit the fill to one screen's pixels (or bare fabric) inside the outline. Everything else inside stays as it is."
                value={paintOver}
                onChange={setPaintOver}
                plates={plates}
                activeOrder={activePlate?.sort_order}
              />
            )}
            {tool === "lineweight" && (
              <div className="space-y-3">
                <Segmented
                  label="Line weight direction"
                  value={lineDir}
                  onChange={setLineDir}
                  options={[
                    {
                      id: "thicken",
                      label: "Thicken",
                      help: "Grow the active screen outward: its outlines get heavier.",
                    },
                    {
                      id: "thin",
                      label: "Thin",
                      help: "Shrink the active screen's outlines. The centre of every line stays.",
                    },
                  ]}
                />
                <label className="block space-y-1.5">
                  <span className="flex justify-between text-xs font-medium text-ink-secondary">
                    Amount <span className="tabular-nums text-ink">{lineAmount} px</span>
                  </span>
                  <input
                    type="range"
                    min={1}
                    max={Math.max(1, maxMorphPx)}
                    value={Math.min(lineAmount, Math.max(1, maxMorphPx))}
                    onChange={(e) => setLineAmount(Number(e.target.value))}
                    style={
                      {
                        "--attr-min": 1,
                        "--attr-max": Math.max(1, maxMorphPx),
                        "--control-value": lineAmount,
                      } as CSSProperties
                    }
                    className="ts-range"
                    aria-label="Line weight amount"
                  />
                  <span className="block text-[11px] text-muted">
                    Screen pixels on every edge
                    {workScale > 1 ? ` (${(lineAmount / workScale).toFixed(1)} artwork px)` : ""}.
                  </span>
                </label>
                <PaintOverSelect
                  label={lineDir === "thicken" ? "Take pixels from" : "Give pixels to"}
                  anyLabel="Every neighbouring ink and fabric"
                  prefix="Only"
                  help="Limit the change to where the active screen meets one other screen (or bare fabric). Other edges stay exactly as they are."
                  value={lineAgainst}
                  onChange={setLineAgainst}
                  plates={plates}
                  activeOrder={activePlate?.sort_order}
                />
                <Button
                  variant="primary"
                  size="sm"
                  fullWidth
                  disabled={!canEdit || !activePlate || isLocked(activePlate)}
                  leftIcon={<LineWeightIcon className="h-3.5 w-3.5" />}
                  onClick={applyLineWeight}
                  {...tip(
                    isLocked(activePlate)
                      ? `${activeName} is locked. Unlock it to change its line weight.`
                      : "Apply to the whole active screen. You can undo it."
                  )}
                >
                  {lineDir === "thicken" ? "Thicken" : "Thin"} {activeName} by {lineAmount} px
                </Button>
              </div>
            )}
            {tool === "smooth" && (
              <div className="space-y-3">
                <Segmented
                  label="Smoothing strength"
                  value={smoothLevel}
                  onChange={setSmoothLevel}
                  options={[
                    {
                      id: "light",
                      label: "Light",
                      help: "Removes one-pixel jitter and small stair steps. Corners stay crisp.",
                    },
                    {
                      id: "medium",
                      label: "Medium",
                      help: "Smooths stair-stepped curves into clean lines. Very sharp corners round slightly.",
                    },
                    {
                      id: "strong",
                      label: "Strong",
                      help: "For rough scans: evens out wobbly outlines. Sharp corners become rounded.",
                    },
                  ]}
                />
                <div
                  role="radiogroup"
                  aria-label="Smooth"
                  className="flex rounded-lg border border-border bg-surface p-0.5"
                >
                  {(
                    [
                      ["plate", activeName, `Smooth only ${activeName}'s outlines.`],
                      ["all", "All screens", "Smooth every screen's outlines in one step."],
                    ] as const
                  ).map(([id, label, help]) => (
                    <button
                      key={id}
                      type="button"
                      role="radio"
                      aria-checked={smoothScope === id}
                      {...tip(help)}
                      onClick={() => setSmoothScope(id)}
                      className={cn(
                        "ts-truncate flex-1 rounded-md px-2 py-1.5 text-xs font-medium",
                        smoothScope === id
                          ? "bg-ink text-white"
                          : "text-ink-secondary hover:bg-subtle"
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <label
                  className="flex items-start gap-2 text-xs text-ink-secondary"
                  {...tip(
                    "Keeps hairlines, dots and rules thinner than the smoothing exactly as they are. Turned off, smoothing can thin or erase lines narrower than the strength: use it only on rough scans, and check the result."
                  )}
                >
                  <input
                    type="checkbox"
                    checked={smoothKeepFine}
                    onChange={(e) => setSmoothKeepFine(e.target.checked)}
                    className="mt-0.5 h-3.5 w-3.5 accent-[var(--accent-solid,#4f46e5)]"
                  />
                  <span>Keep fine lines and dots</span>
                </label>
                <Button
                  variant="primary"
                  size="sm"
                  fullWidth
                  disabled={
                    !canEdit || !activePlate || (smoothScope === "plate" && isLocked(activePlate))
                  }
                  leftIcon={<SmoothEdgeIcon className="h-3.5 w-3.5" />}
                  onClick={() => runSmooth()}
                  {...tip(
                    smoothScope === "plate" && isLocked(activePlate)
                      ? `${activeName} is locked. Unlock it to smooth its edges.`
                      : "Smooth every outline at once. You can undo it."
                  )}
                >
                  {smoothScope === "plate" ? `Smooth all of ${activeName}` : "Smooth all screens"}
                </Button>
              </div>
            )}
            {tool === "cleanup" && (
              <div className="space-y-3">
                <label className="block space-y-1.5">
                  <span className="flex justify-between text-xs font-medium text-ink-secondary">
                    Remove specks smaller than{" "}
                    <span className="tabular-nums text-ink">{cleanupArea} px</span>
                  </span>
                  {workScale > 1 && (
                    <span className="block text-[11px] text-muted">
                      Artwork pixels; the screens are at {workScale}× (
                      {cleanupArea * workScale * workScale} px).
                    </span>
                  )}
                  <input
                    type="range"
                    min={2}
                    max={64}
                    value={cleanupArea}
                    onChange={(e) => setCleanupArea(Number(e.target.value))}
                    style={
                      {
                        "--attr-min": 2,
                        "--attr-max": 64,
                        "--control-value": cleanupArea,
                      } as CSSProperties
                    }
                    className="ts-range"
                    aria-label="Minimum speck size"
                  />
                </label>
                <div
                  role="radiogroup"
                  aria-label="Clean"
                  className="flex rounded-lg border border-border bg-surface p-0.5"
                >
                  {(
                    [
                      ["all", "All screens", "Clean every screen in one step."],
                      ["plate", activeName, `Clean only ${activeName}.`],
                    ] as const
                  ).map(([id, label, help]) => (
                    <button
                      key={id}
                      type="button"
                      role="radio"
                      aria-checked={cleanupScope === id}
                      {...tip(help)}
                      onClick={() => setCleanupScope(id)}
                      className={cn(
                        "ts-truncate flex-1 rounded-md px-2 py-1.5 text-xs font-medium",
                        cleanupScope === id
                          ? "bg-ink text-white"
                          : "text-ink-secondary hover:bg-subtle"
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <Button
                  variant="primary"
                  size="sm"
                  fullWidth
                  disabled={!canEdit}
                  leftIcon={<WandIcon className="h-3.5 w-3.5" />}
                  onClick={runCleanup}
                  {...tip(
                    "Removes islands and fills holes smaller than the size above. Locked screens are left alone. You can undo it."
                  )}
                >
                  Clean up
                </Button>
              </div>
            )}
          </section>

          <section aria-label="Screens" className="space-y-2">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-muted">
              Active screen
            </p>
            <ul className="space-y-0.5">
              {plates.map((p, i) => {
                const active = p.sort_order === activePlate?.sort_order;
                const locked = isLocked(p);
                const cov = coverageOf(p);
                return (
                  <li
                    key={p.id}
                    className={cn(
                      "flex items-center gap-1 rounded-xl transition-colors",
                      active ? "bg-accent-soft ring-1 ring-accent-border" : "hover:bg-subtle"
                    )}
                  >
                    <button
                      type="button"
                      aria-pressed={active}
                      onClick={() => setActiveOrder(p.sort_order)}
                      {...tip(`Make ${p.name} the screen your tools work on.`, { side: "left" })}
                      className="flex min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2 py-1 text-left"
                    >
                      <span className="w-4 text-right text-[11px] tabular-nums text-muted">
                        {i + 1}
                      </span>
                      <span
                        className="ts-colour-swatch h-6 w-6 shrink-0 rounded-md ring-1 ring-black/10"
                        style={{ backgroundColor: p.colour_hex }}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="ts-truncate block text-[13px] font-medium text-ink">
                          {p.name}
                        </span>
                        <span className="text-[11px] text-muted">
                          <span className="font-mono">{p.colour_hex.toUpperCase()}</span>
                          {cov !== null && (
                            <span className="tabular-nums">
                              {" "}
                              · {cov < 0.1 ? "<0.1" : cov.toFixed(1)}%
                            </span>
                          )}
                        </span>
                      </span>
                    </button>
                    <button
                      type="button"
                      disabled={!canEdit}
                      aria-label={locked ? `Unlock ${p.name}` : `Lock ${p.name}`}
                      aria-pressed={locked}
                      {...tip(
                        locked
                          ? "Locked: no tool can change this screen. Click to unlock."
                          : "Lock this screen so no tool, fill or clean-up can change it."
                      )}
                      onClick={() => toggleLock(p)}
                      className={cn(
                        "mr-1 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition-colors disabled:opacity-40",
                        locked ? "text-ink" : "text-muted/60 hover:bg-surface hover:text-ink"
                      )}
                    >
                      {locked ? (
                        <LockIcon className="h-3.5 w-3.5" />
                      ) : (
                        <UnlockIcon className="h-3.5 w-3.5" />
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>

          <section aria-label="History" className="space-y-2">
            <div className="flex items-center justify-between">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-muted">
                History
              </p>
              <div className="flex gap-1">
                <button
                  type="button"
                  onClick={undo}
                  disabled={!canUndo}
                  {...tip("Step back one edit.", { kbd: `${MOD_KEY}Z` })}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium text-ink-secondary hover:bg-subtle disabled:opacity-40"
                >
                  <UndoIcon className="h-3.5 w-3.5" /> Undo
                </button>
                <button
                  type="button"
                  onClick={redo}
                  disabled={!canRedo}
                  {...tip("Bring back the edit you undid.", { kbd: `${MOD_KEY}Shift+Z` })}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium text-ink-secondary hover:bg-subtle disabled:opacity-40"
                >
                  <RedoIcon className="h-3.5 w-3.5" /> Redo
                </button>
              </div>
            </div>
            {ops.length === 0 ? (
              <p className="text-xs text-muted">
                No edits yet. Pick a tool and work on the design.
              </p>
            ) : (
              <ol className="space-y-1">
                {ops.map((o) => (
                  <li
                    key={o.id}
                    className="ts-truncate rounded-lg bg-subtle/60 px-2.5 py-1.5 text-xs text-ink-secondary"
                  >
                    {String(o.parameters_json?._summary ?? o.operation_type)}
                  </li>
                ))}
              </ol>
            )}
          </section>

          <details className="group text-xs text-muted">
            <summary className="cursor-pointer select-none font-medium text-ink-secondary">
              Keyboard shortcuts
            </summary>
            <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
              {[
                ["B / E / G / L / I / K", "Paint, eraser, fill, lasso, pick, clean"],
                ["Space + drag", "Move around"],
                ["[ / ]", "Brush size"],
                ["Ctrl + scroll, + / −", "Zoom"],
                ["0 / 1", "Fit / actual pixels"],
                ["Alt + click", "Pick the screen under the cursor"],
                ["C", "Compare with original"],
                ["Ctrl+Z / Ctrl+Shift+Z", "Undo / redo"],
                ["Ctrl+S", "Save as revision"],
              ].map(([k, v]) => (
                <div key={k} className="contents">
                  <dt className="font-mono text-[11px] text-ink-secondary">{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
          </details>
        </div>
        <div className="space-y-2 border-t border-border-subtle p-4">
          <Button
            variant="primary"
            fullWidth
            disabled={!hasEdits || !canEdit}
            loading={finalBusy === "save"}
            onClick={() => void saveDraft()}
            className="min-h-[46px]"
            {...tip(
              "Saves the retouched screens as a new revision. Export always uses the latest revision; earlier ones stay in the history.",
              { kbd: `${MOD_KEY}S` }
            )}
          >
            {hasEdits
              ? `Save ${unsavedCount} edit${unsavedCount === 1 ? "" : "s"} as new revision`
              : dirty
                ? "No changes to save"
                : "All edits saved"}
          </Button>
          {dirty && (
            <Button
              variant="ghost"
              size="sm"
              fullWidth
              loading={finalBusy === "discard"}
              onClick={() => void discardDraft()}
              {...tip("Throw the edits away. The screens go back to the last saved revision.")}
            >
              Discard edits
            </Button>
          )}
        </div>
      </aside>
    </div>
  );
}
