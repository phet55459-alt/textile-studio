"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { ZoomInIcon, ZoomOutIcon } from "@/components/ui/icons";
import { tip } from "@/components/ui/hint-layer";
import { cn } from "@/lib/cn";

import { useAuthorizedImage } from "./use-authorized-image";

export type StageZoom = "fit" | 1 | 2 | 4 | 8;
const ZOOM_STEPS: StageZoom[] = ["fit", 1, 2, 4, 8];

export interface StageLayer {
  key: string;
  url: string;
  hidden?: boolean;
  /** Show a black-on-white film (invert a white-on-black mask). */
  film?: boolean;
}

function LayerImage({ layer, pixelated }: Readonly<{ layer: StageLayer; pixelated: boolean }>) {
  const { src } = useAuthorizedImage(layer.url);
  if (!src) {
    return null;
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt=""
      draggable={false}
      className={cn(
        "pointer-events-none absolute inset-0 h-full w-full select-none transition-opacity duration-150",
        layer.hidden ? "opacity-0" : "opacity-100",
        layer.film && "invert"
      )}
      style={{ imageRendering: pixelated ? "pixelated" : "auto" }}
    />
  );
}

export interface DesignStageProps {
  width: number;
  height: number;
  layers: StageLayer[];
  /** White paper under transparent layers. */
  paper?: boolean;
  loading?: boolean;
  overlay?: ReactNode;
  toolbar?: ReactNode;
  caption?: ReactNode;
  /** Eyedropper mode: called with the clicked point in 0..1 image coordinates. */
  onPick?: (xNorm: number, yNorm: number) => void;
}

/** Calm canvas: the artwork big and centred, zoom from fit up to 8x with crisp pixels. */
export function DesignStage({
  width,
  height,
  layers,
  paper = true,
  loading = false,
  overlay,
  toolbar,
  caption,
  onPick,
}: DesignStageProps) {
  const [zoom, setZoom] = useState<StageZoom>("fit");
  const scrollRef = useRef<HTMLDivElement>(null);
  const w = Math.max(1, width);
  const h = Math.max(1, height);

  useEffect(() => {
    setZoom("fit");
  }, [width, height]);

  const idx = ZOOM_STEPS.indexOf(zoom);
  // Smooth scaling until the view is close enough to judge single pixels: blocky 2x/4x previews
  // read as jagged edges that the enlarged print files do not have.
  const pixelated = zoom !== "fit" && zoom >= 8;
  const frameStyle =
    zoom === "fit"
      ? {
          aspectRatio: `${w} / ${h}`,
          width: `min(100%, calc((100dvh - 10rem) * ${w / h}))`,
        }
      : { width: `${w * zoom}px`, height: `${h * zoom}px` };

  return (
    <div className="relative flex min-h-0 flex-1 flex-col">
      <div
        ref={scrollRef}
        className={cn(
          "ts-stage relative min-h-0 flex-1",
          zoom === "fit" ? "overflow-hidden" : "overflow-auto"
        )}
      >
        <div
          className={cn(
            "flex min-h-full p-6 sm:p-10",
            zoom === "fit" ? "items-center justify-center" : "w-max items-start justify-start"
          )}
        >
          <div
            className={cn(
              "relative shrink-0 overflow-hidden rounded-[3px] shadow-lift ring-1 ring-black/5",
              paper ? "bg-white" : "ts-checkerboard",
              onPick && "cursor-crosshair ring-2 ring-accent"
            )}
            style={frameStyle}
            data-testid="design-stage-frame"
            onClick={
              onPick
                ? (e) => {
                    const r = e.currentTarget.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) {
                      return;
                    }
                    const x = (e.clientX - r.left) / r.width;
                    const y = (e.clientY - r.top) / r.height;
                    onPick(Math.min(1, Math.max(0, x)), Math.min(1, Math.max(0, y)));
                  }
                : undefined
            }
          >
            {layers.map((layer) => (
              <LayerImage key={layer.key} layer={layer} pixelated={pixelated} />
            ))}
            {loading && <div className="ts-shimmer absolute inset-0 opacity-70" />}
            {overlay}
          </div>
        </div>
      </div>

      <div className="pointer-events-none absolute inset-x-0 bottom-4 flex items-end justify-between gap-3 px-4">
        <div className="pointer-events-auto">{caption}</div>
        <div className="pointer-events-auto flex items-center gap-2">
          {toolbar}
          <div className="flex items-center rounded-full border border-border bg-surface/95 p-1 shadow-panel backdrop-blur">
            <button
              type="button"
              aria-label="Zoom out"
              {...tip("Zoom out")}
              disabled={idx <= 0}
              onClick={() => setZoom(ZOOM_STEPS[Math.max(0, idx - 1)] ?? "fit")}
              className="inline-flex h-8 w-8 items-center justify-center rounded-full text-ink-secondary hover:bg-subtle disabled:opacity-40"
            >
              <ZoomOutIcon className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setZoom("fit")}
              className="h-8 min-w-[3.5rem] rounded-full px-2 text-xs font-medium tabular-nums text-ink-secondary hover:bg-subtle"
              aria-label="Fit to screen"
              {...tip("Fit the whole design in the window")}
            >
              {zoom === "fit" ? "Fit" : `${zoom * 100}%`}
            </button>
            <button
              type="button"
              aria-label="Zoom in"
              {...tip("Zoom in to check fine detail")}
              disabled={idx >= ZOOM_STEPS.length - 1}
              onClick={() => setZoom(ZOOM_STEPS[Math.min(ZOOM_STEPS.length - 1, idx + 1)] ?? "fit")}
              className="inline-flex h-8 w-8 items-center justify-center rounded-full text-ink-secondary hover:bg-subtle disabled:opacity-40"
            >
              <ZoomInIcon className="h-4 w-4" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
