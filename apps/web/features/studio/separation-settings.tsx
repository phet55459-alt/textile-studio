"use client";

import { useCallback, useEffect, useState, type CSSProperties, type ReactNode } from "react";

import { tip } from "@/components/ui/hint-layer";
import { AlertTriangleIcon, CheckCircleIcon, InfoIcon } from "@/components/ui/icons";
import { cn } from "@/lib/cn";
import type { ArtworkAssetItem } from "@/types/api";

/* ------------------------------------------------------------------------------------- */

export type DenoiseLevel = "auto" | "off" | "light" | "medium" | "strong";
export type JpegRepair = "auto" | "on" | "off";
export type ProcessingScale = "auto" | 1 | 2 | 3 | 4;

export interface SeparationOptions {
  denoise: DenoiseLevel;
  jpeg_repair: JpegRepair;
  smoothing: number;
  detail_recovery: boolean;
  min_speckle_px: number;
  processing_scale: ProcessingScale;
}

export const DEFAULT_SEPARATION_OPTIONS: SeparationOptions = {
  denoise: "auto",
  jpeg_repair: "auto",
  smoothing: 1,
  detail_recovery: true,
  min_speckle_px: 4,
  processing_scale: "auto",
};

const PROCESSING_SCALES: readonly ProcessingScale[] = ["auto", 1, 2, 3, 4];
const AUTO_TARGET_LONG_SIDE_PX = 3000;
const MAX_WORKING_MEGAPIXELS = 12;

/**
 * The working-resolution factor the server picks (mirrors `choose_processing_scale`):
 * web-size art is rebuilt to a ~3000 px long side, a file with a real resolution only up to
 * ~300 dpi, never past 4x or 12 MP.
 */
export function chooseProcessingScale(
  width: number,
  height: number,
  requested: ProcessingScale = "auto",
  dpi?: number | null,
  maxMegapixels: number = MAX_WORKING_MEGAPIXELS
): number {
  if (!(width > 0 && height > 0)) {
    return 1;
  }
  let k: number;
  if (requested === "auto") {
    k = Math.round(AUTO_TARGET_LONG_SIDE_PX / Math.max(width, height));
    if (dpi && dpi > 96) {
      k = Math.min(k, Math.max(1, Math.round(300 / dpi)));
    }
  } else {
    k = requested;
  }
  k = Math.max(1, Math.min(4, k));
  while (k > 1 && width * height * k * k > maxMegapixels * 1_000_000) {
    k -= 1;
  }
  return k;
}

export function isDefaultOptions(o: SeparationOptions): boolean {
  return sameOptions(o, DEFAULT_SEPARATION_OPTIONS);
}

const DENOISE_LEVELS: readonly DenoiseLevel[] = ["auto", "off", "light", "medium", "strong"];
const JPEG_REPAIRS: readonly JpegRepair[] = ["auto", "on", "off"];

export function sameOptions(a: SeparationOptions, b: SeparationOptions): boolean {
  return (Object.keys(DEFAULT_SEPARATION_OPTIONS) as (keyof SeparationOptions)[]).every(
    (k) => a[k] === b[k]
  );
}

/** The options a finished separation actually ran with (older runs fall back to the defaults). */
export function optionsFromSettings(
  settings: Record<string, unknown> | null | undefined
): SeparationOptions | null {
  if (!settings) {
    return null;
  }
  const d = DEFAULT_SEPARATION_OPTIONS;
  const denoise = DENOISE_LEVELS.find((v) => v === settings.denoise) ?? d.denoise;
  const jpeg = JPEG_REPAIRS.find((v) => v === settings.jpeg_repair) ?? d.jpeg_repair;
  const smoothing = typeof settings.smoothing === "number" ? settings.smoothing : d.smoothing;
  const recovery =
    typeof settings.detail_recovery === "boolean" ? settings.detail_recovery : d.detail_recovery;
  const speckle =
    typeof settings.min_speckle_px === "number" ? settings.min_speckle_px : d.min_speckle_px;
  const scale =
    PROCESSING_SCALES.find((v) => v === settings.processing_scale) ?? d.processing_scale;
  return {
    denoise,
    jpeg_repair: jpeg,
    smoothing,
    detail_recovery: recovery,
    min_speckle_px: speckle,
    processing_scale: scale,
  };
}

export interface SeparationOptionsState {
  options: SeparationOptions;
  update: (patch: Partial<SeparationOptions>) => void;
  /** Back to fully automatic processing. */
  reset: () => void;
  /** True when the options differ from what the current screens were made with. */
  changedSinceRun: boolean;
}

/**
 * Per-design separation options. The finished separation is the source of truth; changes the
 * user makes before the next run are kept in the browser so a reload does not lose them, and
 * are dropped as soon as a separation made with them arrives.
 */
export function useSeparationOptions(
  jobId: string,
  saved: SeparationOptions | null
): SeparationOptionsState {
  const key = `ts.sepopts.${jobId}`;
  const [override, setOverride] = useState<SeparationOptions | null>(null);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(key);
      setOverride(
        raw
          ? { ...DEFAULT_SEPARATION_OPTIONS, ...(JSON.parse(raw) as Partial<SeparationOptions>) }
          : null
      );
    } catch {
      setOverride(null);
    }
  }, [key]);

  const persist = useCallback(
    (next: SeparationOptions | null) => {
      try {
        if (next) {
          window.localStorage.setItem(key, JSON.stringify(next));
        } else {
          window.localStorage.removeItem(key);
        }
      } catch {
        // storage full / disabled: the options still apply for this visit
      }
    },
    [key]
  );

  // The server caught up (a separation ran with these options): stop overriding it.
  useEffect(() => {
    if (override && saved && sameOptions(override, saved)) {
      setOverride(null);
      persist(null);
    }
  }, [override, persist, saved]);

  const options = override ?? saved ?? DEFAULT_SEPARATION_OPTIONS;

  const update = useCallback(
    (patch: Partial<SeparationOptions>) => {
      setOverride((prev) => {
        const next = { ...(prev ?? saved ?? DEFAULT_SEPARATION_OPTIONS), ...patch };
        persist(next);
        return next;
      });
    },
    [persist, saved]
  );

  const reset = useCallback(() => {
    setOverride(DEFAULT_SEPARATION_OPTIONS);
    persist(DEFAULT_SEPARATION_OPTIONS);
  }, [persist]);

  return {
    options,
    update,
    reset,
    changedSinceRun: Boolean(saved) && !sameOptions(options, saved ?? options),
  };
}

/* ------------------------------------------------------------------------------------- */

function Segmented<T extends string | number>({
  label,
  value,
  options,
  onChange,
  disabled,
}: Readonly<{
  label: string;
  value: T;
  /** [value, label, optional hover hint explaining what the choice does] */
  options: readonly (readonly [T, string, string?])[];
  onChange: (v: T) => void;
  disabled?: boolean;
}>) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="flex rounded-lg border border-border bg-surface p-0.5"
    >
      {options.map(([id, text, hint]) => (
        <button
          key={String(id)}
          type="button"
          role="radio"
          aria-checked={value === id}
          disabled={disabled}
          onClick={() => onChange(id)}
          {...(hint ? tip(hint, { title: text }) : {})}
          className={cn(
            "flex-1 rounded-md px-1.5 py-1.5 text-xs font-medium transition-colors disabled:opacity-50",
            value === id ? "bg-ink text-white" : "text-ink-secondary hover:bg-subtle"
          )}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

function Field({
  title,
  help,
  children,
}: Readonly<{ title: ReactNode; help?: ReactNode; children: ReactNode }>) {
  return (
    <div className="space-y-1.5">
      <p className="text-xs font-semibold text-ink-secondary">{title}</p>
      {children}
      {help && <p className="text-[11px] leading-relaxed text-muted">{help}</p>}
    </div>
  );
}

export function EnhancementControls({
  options,
  onChange,
  isJpeg,
  disabled,
}: Readonly<{
  options: SeparationOptions;
  onChange: (patch: Partial<SeparationOptions>) => void;
  isJpeg: boolean;
  disabled?: boolean;
}>) {
  return (
    <div className="space-y-4">
      <Field
        title="Noise & grain cleanup"
        help="Smooths scanner noise, fabric texture and JPEG grain inside flat colours while keeping edges sharp. Auto measures the noise in your file."
      >
        <Segmented
          label="Noise cleanup"
          value={options.denoise}
          onChange={(v) => onChange({ denoise: v })}
          disabled={disabled}
          options={[
            ["auto", "Auto", "Measures the grain in your file and picks the right strength."],
            ["off", "Off", "Use the pixels exactly as uploaded. Best for clean digital artwork."],
            ["light", "Light", "Removes faint grain. Good for clean scans and high-quality JPEGs."],
            ["medium", "Medium", "For visible scanner noise, fabric weave or heavy JPEG grain."],
            [
              "strong",
              "Strong",
              "For very noisy photos or old scans. May soften the finest texture.",
            ],
          ]}
        />
      </Field>
      <Field
        title="JPEG colour repair"
        help={
          isJpeg
            ? "JPEG stores colour at half resolution, so thin lines and small dots bleed. Repair rebuilds colour edges from the sharp lightness detail."
            : "Only needed for JPEG files. Auto turns it on when the file uses JPEG colour compression."
        }
      >
        <Segmented
          label="JPEG colour repair"
          value={options.jpeg_repair}
          onChange={(v) => onChange({ jpeg_repair: v })}
          disabled={disabled}
          options={[
            ["auto", "Auto", "Turns repair on only when the file uses JPEG colour compression."],
            ["on", "On", "Always rebuild colour edges, e.g. for a PNG saved from an old JPEG."],
            ["off", "Off", "Use the colours exactly as stored in the file."],
          ]}
        />
      </Field>
    </div>
  );
}

function smoothLabel(v: number): string {
  if (v === 0) {
    return "Off";
  }
  if (v < 0.75) {
    return "Crisp";
  }
  if (v <= 1.25) {
    return "Balanced";
  }
  return v <= 2 ? "Smooth" : "Very smooth";
}

const DETAIL_STEPS = [
  [0, "Keep all", "Keeps every pixel-sized speck. Only for artwork that is already clean."],
  [2, "Fine", "Removes only the tiniest specks. For delicate prints with dot texture."],
  [4, "Standard", "Recommended. Removes specks that would not engrave, keeps real dots."],
  [8, "Clean", "Removes larger specks too. Good for scanned or noisy artwork."],
  [16, "Extra clean", "Bold, flat screens. Small dots and texture merge into nearby colour."],
] as const;

export function DetailControls({
  options,
  onChange,
  disabled,
}: Readonly<{
  options: SeparationOptions;
  onChange: (patch: Partial<SeparationOptions>) => void;
  disabled?: boolean;
}>) {
  const smooth = options.smoothing;
  return (
    <div className="space-y-4">
      <Field
        title="Smallest detail kept"
        help="Specks smaller than this merge into the surrounding colour (they would not engrave cleanly). Genuine accent dots and hairlines are always kept."
      >
        <Segmented
          label="Smallest detail kept"
          value={options.min_speckle_px}
          onChange={(v) => onChange({ min_speckle_px: v })}
          disabled={disabled}
          options={DETAIL_STEPS}
        />
      </Field>
      <Field
        title={
          <span className="flex justify-between">
            Edge smoothing
            <span className="font-normal tabular-nums text-muted">{smoothLabel(smooth)}</span>
          </span>
        }
        help="Higher values give calmer, cleaner contours on noisy scans; lower values follow the artwork pixel for pixel."
      >
        <input
          type="range"
          min={0}
          max={3}
          step={0.25}
          value={smooth}
          disabled={disabled}
          onChange={(e) => onChange({ smoothing: Number(e.target.value) })}
          aria-label="Edge smoothing"
          aria-valuetext={smoothLabel(smooth)}
          {...tip("Drag left for crisp, pixel-exact edges; right for calmer, rounder contours.", {
            title: `Edge smoothing: ${smoothLabel(smooth)}`,
          })}
          style={{ "--attr-min": 0, "--attr-max": 3, "--control-value": smooth } as CSSProperties}
          className="ts-range"
        />
      </Field>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          className="ts-checkbox mt-0.5 h-4 w-4"
          checked={options.detail_recovery}
          disabled={disabled}
          onChange={(e) => onChange({ detail_recovery: e.target.checked })}
        />
        <span className="space-y-0.5">
          <span className="block text-xs font-semibold text-ink-secondary">Fine-line recovery</span>
          <span className="block text-[11px] leading-relaxed text-muted">
            Keeps hairlines, outlines between two colours and small dots continuous, even in
            compressed files.
          </span>
        </span>
      </label>
    </div>
  );
}

export interface ArtworkSize {
  width: number;
  height: number;
  dpi?: number | null;
}

export function ResolutionControls({
  options,
  onChange,
  artwork,
  disabled,
}: Readonly<{
  options: SeparationOptions;
  onChange: (patch: Partial<SeparationOptions>) => void;
  artwork: ArtworkSize | null;
  disabled?: boolean;
}>) {
  const k = artwork
    ? chooseProcessingScale(artwork.width, artwork.height, options.processing_scale, artwork.dpi)
    : null;
  const capped = artwork && options.processing_scale !== "auto" && k !== options.processing_scale;
  return (
    <Field
      title={
        <span className="flex justify-between">
          Screen resolution
          {artwork && k !== null && (
            <span className="font-normal tabular-nums text-muted">
              {(artwork.width * k).toLocaleString()} × {(artwork.height * k).toLocaleString()} px
            </span>
          )}
        </span>
      }
      help={
        <>
          Colours are separated at your file&apos;s own resolution, then every screen is rebuilt at
          this size from the artwork&apos;s edge detail, so curves print smooth instead of stepped.
          {capped ? " Limited to 12 megapixels for this file." : ""}
        </>
      }
    >
      <Segmented
        label="Screen resolution"
        value={options.processing_scale}
        onChange={(v) => onChange({ processing_scale: v })}
        disabled={disabled}
        options={[
          [
            "auto",
            k !== null && options.processing_scale === "auto" ? `Auto ${k}×` : "Auto",
            "Recommended. Picks the size that gives about 300 dpi on the printed fabric.",
          ],
          [
            1,
            "Original",
            "Keeps your file's own pixel size. Fastest, but curves can look stepped.",
          ],
          [2, "2×", "Twice the width and height. Smoother edges, small extra time."],
          [3, "3×", "Three times the size. Very smooth curves for fine line work."],
          [4, "4×", "Four times the size. For small files that print large. Slowest."],
        ]}
      />
    </Field>
  );
}

/** One-line summary of the chosen options, for a collapsed settings header. */
export function describeOptions(o: SeparationOptions): string {
  if (isDefaultOptions(o)) {
    return "Automatic, tuned to this file";
  }
  const d = DEFAULT_SEPARATION_OPTIONS;
  const parts: string[] = [];
  if (o.min_speckle_px !== d.min_speckle_px) {
    const step = DETAIL_STEPS.find(([v]) => v === o.min_speckle_px);
    parts.push(`Detail: ${step ? step[1] : `${o.min_speckle_px} px`}`);
  }
  if (o.smoothing !== d.smoothing) {
    parts.push(`Edges: ${smoothLabel(o.smoothing)}`);
  }
  if (o.denoise !== d.denoise) {
    parts.push(`Noise cleanup: ${o.denoise.charAt(0).toUpperCase()}${o.denoise.slice(1)}`);
  }
  if (o.jpeg_repair !== d.jpeg_repair) {
    parts.push(`JPEG repair: ${o.jpeg_repair === "on" ? "On" : "Off"}`);
  }
  if (!o.detail_recovery) {
    parts.push("Fine-line recovery off");
  }
  if (o.processing_scale !== d.processing_scale) {
    parts.push(
      o.processing_scale === 1 ? "Original resolution" : `Resolution: ${o.processing_scale}×`
    );
  }
  return parts.join(" · ");
}

/** What the separation actually did to the file, from the run's input report. */
export function describeInputReport(
  report: Record<string, unknown> | null | undefined
): string | null {
  if (!report) {
    return null;
  }
  const parts: string[] = [];
  const den = String(report.denoise_applied ?? "off");
  parts.push(
    den === "off"
      ? "No noise cleanup needed"
      : `${den.charAt(0).toUpperCase()}${den.slice(1)} noise cleanup`
  );
  if (report.jpeg_repair_applied === true) {
    parts.push("JPEG colour repair");
  }
  if (report.detail_recovery === true) {
    parts.push("fine-line recovery");
  }
  const k = typeof report.processing_scale === "number" ? report.processing_scale : 1;
  const sw = typeof report.source_width === "number" ? report.source_width : null;
  const sh = typeof report.source_height === "number" ? report.source_height : null;
  if (k > 1) {
    parts.push(
      sw && sh
        ? `screens rebuilt at ${k}× (${(sw * k).toLocaleString()} × ${(sh * k).toLocaleString()} px)`
        : `screens rebuilt at ${k}×`
    );
  }
  return parts.join(" · ");
}

/* ------------------------------------------------------------------------------------- */

export interface QualityItem {
  tone: "good" | "info" | "warn";
  title: string;
  detail: string;
}

export function isJpegAsset(
  src: Pick<ArtworkAssetItem, "mime_type" | "original_filename">
): boolean {
  return /jpe?g/i.test(src.mime_type) || /\.jpe?g$/i.test(src.original_filename);
}

/** Plain-language checks of what the file allows, before any processing. */
export function assessArtwork(
  src: ArtworkAssetItem,
  inputReport?: Record<string, unknown> | null
): QualityItem[] {
  const items: QualityItem[] = [];
  const dpi = src.embedded_dpi_x ? Math.round(src.embedded_dpi_x) : null;
  const w = src.width ?? 0;
  const h = src.height ?? 0;
  const k = chooseProcessingScale(w, h, "auto", dpi);
  const rebuilt = `Screens are separated at this size and rebuilt at ${k}× (${(w * k).toLocaleString()} × ${(h * k).toLocaleString()} px) from the artwork's edge detail, so contours print smooth.`;
  if (dpi && dpi >= 240) {
    items.push({
      tone: "good",
      title: `${dpi} dpi`,
      detail: "Enough resolution for clean engraving at full size.",
    });
  } else if (dpi && dpi > 96) {
    items.push({
      tone: "info",
      title: `${dpi} dpi`,
      detail: k > 1 ? rebuilt : "Screens are rendered at 300 dpi with edge-aware scaling.",
    });
  } else if (Math.max(w, h) < 1500) {
    items.push({
      tone: Math.max(w, h) < 800 ? "warn" : "info",
      title: `Small file (${w.toLocaleString()} × ${h.toLocaleString()} px)`,
      detail: `${k > 1 ? `${rebuilt} ` : ""}A larger original will still hold the finest lines best.`,
    });
  } else {
    items.push({
      tone: "good",
      title: `${w.toLocaleString()} × ${h.toLocaleString()} px`,
      detail:
        k > 1
          ? rebuilt
          : "Enough pixels for clean screens; set the print size at export (rendered at 300 dpi).",
    });
  }
  if (isJpegAsset(src)) {
    items.push({
      tone: "info",
      title: "JPEG compression",
      detail: "Colour bleed around fine detail is repaired automatically before separating.",
    });
  } else {
    items.push({
      tone: "good",
      title: "Lossless file",
      detail: "No compression damage to repair.",
    });
  }
  if (src.colour_mode && /cmyk/i.test(src.colour_mode)) {
    items.push({
      tone: "info",
      title: "CMYK artwork",
      detail: "Converted to RGB with its colour profile for matching.",
    });
  }
  if (src.has_alpha) {
    items.push({
      tone: "info",
      title: "Transparency",
      detail: "Transparent areas are left as bare fabric (no screen).",
    });
  }
  const sigma = typeof inputReport?.noise_sigma === "number" ? inputReport.noise_sigma : null;
  if (sigma !== null) {
    const applied = String(inputReport?.denoise_applied ?? "off");
    const level =
      sigma < 0.8
        ? "clean"
        : sigma < 2
          ? "slight noise"
          : sigma < 4
            ? "noticeable noise"
            : "heavy noise";
    items.push({
      tone: sigma < 2 ? "good" : "info",
      title: `Measured: ${level}`,
      detail:
        applied === "off"
          ? "No noise cleanup was needed."
          : `Cleaned with ${applied} noise reduction.`,
    });
  }
  return items;
}

export function QualityList({ items }: Readonly<{ items: QualityItem[] }>) {
  return (
    <ul className="space-y-2.5">
      {items.map((it) => (
        <li key={it.title} className="flex gap-2.5">
          {it.tone === "good" ? (
            <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-status-successText" />
          ) : it.tone === "warn" ? (
            <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-status-warningText" />
          ) : (
            <InfoIcon className="mt-0.5 h-4 w-4 shrink-0 text-accent-text" />
          )}
          <span className="min-w-0">
            <span className="block text-sm font-medium text-ink">{it.title}</span>
            <span className="block text-xs leading-relaxed text-muted">{it.detail}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}
