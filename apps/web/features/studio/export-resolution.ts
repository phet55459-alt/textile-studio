import type { ExportResolutionInputs } from "@/types/api";

/** How the artwork's resolution was decided (mirrors the server's `source_dpi_origin`). */
export type SourceDpiOrigin = "override" | "embedded" | "assumed" | "assumed_production";

export interface OutputPlan {
  ok: boolean;
  width: number;
  height: number;
  megapixels: number;
  /** Print size of the artwork, in millimetres. */
  widthMm: number;
  heightMm: number;
  /** Resolution the artwork is taken to have (per artwork pixel, before any working scale). */
  sourceDpi: number;
  origin: SourceDpiOrigin;
  resampled: boolean;
  /** Why the output can't be made (too large), when `ok` is false. */
  message?: string;
}

function pyRound(x: number): number {
  // Python's round(): halves go to the even neighbour, so sizes match the server exactly.
  const f = Math.floor(x);
  const d = x - f;
  if (Math.abs(d - 0.5) < 1e-9) {
    return f % 2 === 0 ? f : f + 1;
  }
  return Math.round(x);
}

function exceeds(w: number, h: number, sx: number, sy: number, maxMp: number): boolean {
  return (
    Math.max(1, pyRound(w * Math.max(1, sx))) * Math.max(1, pyRound(h * Math.max(1, sy))) >
    maxMp * 1_000_000
  );
}

/**
 * The output an export will produce, worked out exactly as the server's
 * `plan_output_resolution` does: same print size, same pixel size, same limit.
 * `targetDpi` null means "Original" (no resampling).
 */
export function planOutput(
  inp: ExportResolutionInputs,
  targetDpi: number | null,
  sourceDpiOverride: number | null = null
): OutputPlan {
  const w = inp.canvas_width;
  const h = inp.canvas_height;
  let dpiX: number;
  let dpiY: number;
  let origin: SourceDpiOrigin;
  if (sourceDpiOverride !== null && sourceDpiOverride > 0) {
    dpiX = dpiY = sourceDpiOverride;
    origin = "override";
  } else {
    const ex = inp.embedded_dpi_x && inp.embedded_dpi_x > 0 ? inp.embedded_dpi_x : null;
    const ey = inp.embedded_dpi_y && inp.embedded_dpi_y > 0 ? inp.embedded_dpi_y : null;
    if (ex === null && ey === null) {
      dpiX = dpiY = inp.assumed_source_dpi;
      origin = "assumed";
    } else {
      dpiX = ex ?? (ey as number);
      dpiY = ey ?? dpiX;
      origin = "embedded";
    }
  }
  const scale = inp.source_pixel_scale;
  const artDpi = dpiX;
  if (scale > 0 && Math.abs(scale - 1) > 1e-9) {
    dpiX *= scale;
    dpiY *= scale;
  }
  const base = { sourceDpi: artDpi, origin };
  if (targetDpi === null) {
    return {
      ok: true,
      width: w,
      height: h,
      megapixels: (w * h) / 1e6,
      widthMm: (w / dpiX) * 25.4,
      heightMm: (h / dpiY) * 25.4,
      resampled: false,
      ...base,
    };
  }
  const target = targetDpi;
  if (
    origin === "assumed" &&
    exceeds(w, h, target / dpiX, target / dpiY, inp.max_output_megapixels)
  ) {
    dpiX = dpiY = target;
    origin = "assumed_production";
  }
  const sx = Math.max(1, target / dpiX);
  const sy = Math.max(1, target / dpiY);
  const outW = sx <= 1 + 1e-9 ? w : Math.max(1, pyRound(w * sx));
  const outH = sy <= 1 + 1e-9 ? h : Math.max(1, pyRound(h * sy));
  const plan: OutputPlan = {
    ok: outW * outH <= inp.max_output_megapixels * 1_000_000,
    width: outW,
    height: outH,
    megapixels: (outW * outH) / 1e6,
    widthMm: (w / dpiX) * 25.4,
    heightMm: (h / dpiY) * 25.4,
    resampled: outW !== w || outH !== h,
    sourceDpi: origin === "assumed_production" ? target / (scale || 1) : artDpi,
    origin,
  };
  if (!plan.ok) {
    plan.message = `${target} dpi at this print size would be ${outW.toLocaleString()} × ${outH.toLocaleString()} px (${plan.megapixels.toFixed(0)} MP), above the ${inp.max_output_megapixels.toFixed(0)} MP limit. Set the artwork's real resolution or choose a lower dpi.`;
  }
  return plan;
}

/** "67 × 116 cm" (or mm below 10 cm). */
export function formatPrintSize(widthMm: number, heightMm: number): string {
  if (widthMm < 100 && heightMm < 100) {
    return `${Math.round(widthMm)} × ${Math.round(heightMm)} mm`;
  }
  const cm = (v: number) => (v >= 100 ? Math.round(v / 10) : Math.round(v) / 10).toString();
  return `${cm(widthMm)} × ${cm(heightMm)} cm`;
}

/** Outputs this big take minutes and make files of several hundred MB. */
export const LARGE_OUTPUT_MP = 50;

/** Plain-language names for the export's progress stages (from the server). */
export const EXPORT_STAGE_TEXT: Record<string, string> = {
  queued: "Waiting to start…",
  loading_revision_plates: "Loading the screens…",
  rendering_and_verifying_deliverables: "Preparing the screens…",
  resampling_screens: "Redrawing every screen at print resolution…",
  counting_ink: "Measuring ink coverage…",
  building_files: "Building the files…",
  building_photoshop_layers: "Building smooth layers and spot channels…",
  writing_tiff_screens: "Writing the engraving TIFFs…",
  packing_zip: "Packing the ZIP…",
  verifying_files: "Checking every file opens correctly…",
  verified: "Checked. Saving…",
  storing_private_deliverables: "Saving the file…",
};
