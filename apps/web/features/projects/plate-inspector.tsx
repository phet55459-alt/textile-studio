"use client";

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent,
  type PointerEvent,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import {
  ApiClientError,
  fetchAuthorizedAssetBlobUrl,
  fetchAuthorizedFileBlob,
  fetchPlateOverlayPreview,
  getAssetPreviewUrl,
  getPaletteCompositePreviewUrl,
  getPaletteExportZipUrl,
  getPalettePlateInventory,
  getPalettePlateOverlayUrl,
  getPalettePlateSvgUrl,
  sampleArtworkPixel,
} from "@/services/api-client";
import type {
  ArtworkAssetItem,
  PaletteDetail,
  PaletteEntryItem,
  PalettePlateInventoryItem,
  PixelSampleItem,
} from "@/types/api";

type ViewMode = "original" | "composite" | "split" | "heatmap" | "grid" | "film";
type GarmentBackdrop = "checker" | "ivory" | "navy";
type ZoomLevel = 1 | 2 | 4;

export interface PlateInspectorProps {
  organizationId: string;
  jobId: string;
  sourceAsset: ArtworkAssetItem;
  activePalette: PaletteDetail | null;
  inspectedEntryId: string | null;
  onSelectEntryForPlate: (entryId: string | null) => void;
  canEditPalette?: boolean;
  onIncreaseTargetColours?: (nextTargetColours: number) => void;
  onPinColourToPalette?: (colour: {
    hex_value: string;
    rgb_r?: number;
    rgb_g?: number;
    rgb_b?: number;
    display_name?: string | null;
  }) => Promise<void>;
}

function safeRevoke(url: string | null) {
  if (url && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
    URL.revokeObjectURL(url);
  }
}

function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.setTimeout(() => safeRevoke(url), 1000);
}

function backdropClass(backdrop: GarmentBackdrop): string {
  switch (backdrop) {
    case "ivory":
      return "bg-[#FAF9F5] text-slate-900";
    case "navy":
      return "bg-[#18366F] text-white";
    default:
      return "ts-checkerboard";
  }
}

/**
 * Interactive Multi-Plate Separation Inspector, B&W Film Positive Viewer, Contact Sheet Grid,
 * VTracer Vector SVG / ZIP Downloader, and Full-Res 5x5 Magnifier Loupe Pixel Eyedropper.
 */
export function PlateInspector({
  organizationId,
  jobId,
  sourceAsset,
  activePalette,
  inspectedEntryId,
  onSelectEntryForPlate,
  canEditPalette = false,
  onIncreaseTargetColours,
  onPinColourToPalette,
}: PlateInspectorProps) {
  const [viewMode, setViewMode] = useState<ViewMode>(activePalette ? "split" : "original");
  const hasAutoSwitchedToSplitRef = useRef(Boolean(activePalette));
  const [cleanupPx, setCleanupPx] = useState<number>(0);
  const [chokePx, setChokePx] = useState<number>(1);
  const [backdrop, setBackdrop] = useState<GarmentBackdrop>("checker");
  const [showUnderbaseFilm, setShowUnderbaseFilm] = useState<boolean>(false);
  const [halftoneEnabled, setHalftoneEnabled] = useState<boolean>(false);
  const [halftoneLpi, setHalftoneLpi] = useState<number>(45);

  const [zoomLevel, setZoomLevel] = useState<ZoomLevel>(1);
  const [panOffset, setPanOffset] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [overlayOpacity, setOverlayOpacity] = useState<number>(90);
  const dragStateRef = useRef<{
    active: boolean;
    startX: number;
    startY: number;
    origX: number;
    origY: number;
    moved: boolean;
  } | null>(null);
  const suppressNextClickRef = useRef(false);

  const [origUrl, setOrigUrl] = useState<string | null>(null);
  const [compUrl, setCompUrl] = useState<string | null>(null);
  const [plateOverlayUrl, setPlateOverlayUrl] = useState<string | null>(null);
  const [plateMatchedPct, setPlateMatchedPct] = useState<number | null>(null);
  const [heatmapUrl, setHeatmapUrl] = useState<string | null>(null);
  const [heatmapTolPct, setHeatmapTolPct] = useState<number | null>(null);
  const [loadingHeatmap, setLoadingHeatmap] = useState(false);
  const [filmUrl, setFilmUrl] = useState<string | null>(null);
  const [filmMatchedPct, setFilmMatchedPct] = useState<number | null>(null);
  const [gridCutoutUrls, setGridCutoutUrls] = useState<Record<string, string>>({});
  const [inventory, setInventory] = useState<PalettePlateInventoryItem | null>(null);

  const [loadingComposite, setLoadingComposite] = useState(false);
  const [loadingPlate, setLoadingPlate] = useState(false);
  const [loadingFilm, setLoadingFilm] = useState(false);
  const [exportingZip, setExportingZip] = useState(false);
  const [exportingSvgId, setExportingSvgId] = useState<string | null>(null);
  const [pinningHex, setPinningHex] = useState<string | null>(null);

  const [sampling, setSampling] = useState(false);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const [samplePin, setSamplePin] = useState<{ xNorm: number; yNorm: number } | null>(null);
  const [pixelSample, setPixelSample] = useState<PixelSampleItem | null>(null);

  const inspectedEntry: PaletteEntryItem | null = useMemo(() => {
    if (!activePalette || !inspectedEntryId) {
      return null;
    }
    return activePalette.entries.find((e) => e.id === inspectedEntryId) ?? null;
  }, [activePalette, inspectedEntryId]);

  const activeFilmTarget: PaletteEntryItem | null = useMemo(() => {
    if (inspectedEntry) {
      return inspectedEntry;
    }
    if (activePalette && activePalette.entries.length > 0) {
      return activePalette.entries[0] ?? null;
    }
    return null;
  }, [activePalette, inspectedEntry]);

  const paletteSignature = useMemo(() => {
    if (!activePalette) {
      return "none";
    }
    return `${activePalette.id}:${activePalette.updated_at}:${activePalette.entries
      .map((e) => `${e.id}:${e.hex_value}:${e.is_selected}`)
      .join(",")}`;
  }, [activePalette]);

  // Open Side-by-Side comparison cleanly the first time a palette finishes generating
  useEffect(() => {
    if (!activePalette) {
      hasAutoSwitchedToSplitRef.current = false;
      if (viewMode !== "original") {
        setViewMode("original");
      }
      return;
    }
    if (!hasAutoSwitchedToSplitRef.current) {
      hasAutoSwitchedToSplitRef.current = true;
      setViewMode("split");
    }
  }, [activePalette, viewMode]);

  // Clear stale pixel pin & zoom pan when source artwork changes
  useEffect(() => {
    setSamplePin(null);
    setPixelSample(null);
    setSampleError(null);
    setZoomLevel(1);
    setPanOffset({ x: 0, y: 0 });
  }, [sourceAsset.id]);

  // Load authenticated original preview image cleanly
  useEffect(() => {
    if (sourceAsset.preview_status !== "ready") {
      setOrigUrl(null);
      return;
    }
    const ctrl = new AbortController();
    let createdUrl: string | null = null;
    void fetchAuthorizedAssetBlobUrl(
      getAssetPreviewUrl(organizationId, jobId, sourceAsset.id),
      ctrl.signal
    )
      .then((url) => {
        createdUrl = url;
        setOrigUrl(url);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setOrigUrl(null);
        }
      });
    return () => {
      ctrl.abort();
      safeRevoke(createdUrl);
    };
  }, [jobId, organizationId, sourceAsset.id, sourceAsset.preview_status]);

  // Load Quantized Composite preview dynamically whenever active palette or speckle cleanup changes
  useEffect(() => {
    if (!activePalette || (viewMode !== "composite" && viewMode !== "split")) {
      setCompUrl(null);
      setLoadingComposite(false);
      return;
    }
    const ctrl = new AbortController();
    let createdUrl: string | null = null;
    setLoadingComposite(true);
    void fetchAuthorizedAssetBlobUrl(
      getPaletteCompositePreviewUrl(organizationId, jobId, activePalette.id, cleanupPx),
      ctrl.signal
    )
      .then((url) => {
        createdUrl = url;
        setCompUrl(url);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setCompUrl(null);
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) {
          setLoadingComposite(false);
        }
      });
    return () => {
      ctrl.abort();
      safeRevoke(createdUrl);
    };
  }, [activePalette, cleanupPx, jobId, organizationId, paletteSignature, viewMode]);

  // Load isolated Colour Plate highlight mask overlay whenever a swatch is inspected
  useEffect(() => {
    if (!activePalette || !inspectedEntry) {
      setPlateOverlayUrl(null);
      setPlateMatchedPct(null);
      setLoadingPlate(false);
      return;
    }
    const ctrl = new AbortController();
    let createdUrl: string | null = null;
    setLoadingPlate(true);
    void fetchPlateOverlayPreview(
      getPalettePlateOverlayUrl(
        organizationId,
        jobId,
        activePalette.id,
        inspectedEntry.id,
        cleanupPx,
        "overlay",
        chokePx
      ),
      ctrl.signal
    )
      .then(({ objectUrl, matchedPercent }) => {
        createdUrl = objectUrl;
        setPlateOverlayUrl(objectUrl);
        setPlateMatchedPct(matchedPercent);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setPlateOverlayUrl(null);
          setPlateMatchedPct(null);
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) {
          setLoadingPlate(false);
        }
      });
    return () => {
      ctrl.abort();
      safeRevoke(createdUrl);
    };
  }, [activePalette, chokePx, cleanupPx, inspectedEntry, jobId, organizationId, paletteSignature]);

  // Load per-plate inventory & composite validation telemetry when activePalette is shown
  useEffect(() => {
    if (
      !activePalette ||
      (viewMode !== "composite" &&
        viewMode !== "split" &&
        viewMode !== "grid" &&
        viewMode !== "film" &&
        viewMode !== "heatmap")
    ) {
      return;
    }
    let cancelled = false;
    void getPalettePlateInventory(organizationId, jobId, activePalette.id, cleanupPx, chokePx)
      .then((inv) => {
        if (!cancelled) {
          setInventory(inv);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setInventory(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activePalette, chokePx, cleanupPx, jobId, organizationId, paletteSignature, viewMode]);

  // Load CIEDE2000 Error Heatmap overlay when Error Heatmap tab is active
  useEffect(() => {
    if (!activePalette || viewMode !== "heatmap") {
      setHeatmapUrl(null);
      setHeatmapTolPct(null);
      setLoadingHeatmap(false);
      return;
    }
    const ctrl = new AbortController();
    let createdUrl: string | null = null;
    setLoadingHeatmap(true);
    void fetchPlateOverlayPreview(
      getPalettePlateOverlayUrl(
        organizationId,
        jobId,
        activePalette.id,
        null,
        cleanupPx,
        "error_heatmap",
        chokePx
      ),
      ctrl.signal
    )
      .then(({ objectUrl, matchedPercent }) => {
        createdUrl = objectUrl;
        setHeatmapUrl(objectUrl);
        setHeatmapTolPct(matchedPercent);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setHeatmapUrl(null);
          setHeatmapTolPct(null);
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) {
          setLoadingHeatmap(false);
        }
      });
    return () => {
      ctrl.abort();
      safeRevoke(createdUrl);
    };
  }, [activePalette, chokePx, cleanupPx, jobId, organizationId, paletteSignature, viewMode]);

  // Load cutout previews lazily when viewing the Contact Sheet grid
  useEffect(() => {
    if (!activePalette || viewMode !== "grid") {
      setGridCutoutUrls((prev) => {
        Object.values(prev).forEach((u) => safeRevoke(u));
        return {};
      });
      return;
    }
    const ctrl = new AbortController();
    const created: string[] = [];
    const entries = activePalette.entries.slice(0, 16);

    void Promise.all(
      entries.map(async (entry) => {
        try {
          const { objectUrl } = await fetchPlateOverlayPreview(
            getPalettePlateOverlayUrl(
              organizationId,
              jobId,
              activePalette.id,
              entry.id,
              cleanupPx,
              "cutout_color",
              chokePx
            ),
            ctrl.signal
          );
          created.push(objectUrl);
          return [entry.id, objectUrl] as const;
        } catch {
          return null;
        }
      })
    ).then((pairs) => {
      if (ctrl.signal.aborted) {
        created.forEach((u) => safeRevoke(u));
        return;
      }
      const map: Record<string, string> = {};
      for (const pair of pairs) {
        if (pair) {
          map[pair[0]] = pair[1];
        }
      }
      setGridCutoutUrls(map);
    });

    return () => {
      ctrl.abort();
      created.forEach((u) => safeRevoke(u));
    };
  }, [activePalette, chokePx, cleanupPx, jobId, organizationId, paletteSignature, viewMode]);

  // Load B&W Film Positive preview (individual plate OR underbase film, optional AM halftone)
  useEffect(() => {
    if (!activePalette || viewMode !== "film") {
      setFilmUrl(null);
      setFilmMatchedPct(null);
      setLoadingFilm(false);
      return;
    }
    if (!showUnderbaseFilm && !activeFilmTarget) {
      return;
    }
    const ctrl = new AbortController();
    let createdUrl: string | null = null;
    setLoadingFilm(true);
    const url = getPalettePlateOverlayUrl(
      organizationId,
      jobId,
      activePalette.id,
      showUnderbaseFilm ? null : (activeFilmTarget?.id ?? null),
      cleanupPx,
      showUnderbaseFilm ? "underbase_film" : "film_positive",
      chokePx,
      halftoneEnabled,
      halftoneLpi
    );
    void fetchPlateOverlayPreview(url, ctrl.signal)
      .then(({ objectUrl, matchedPercent }) => {
        createdUrl = objectUrl;
        setFilmUrl(objectUrl);
        setFilmMatchedPct(matchedPercent);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setFilmUrl(null);
          setFilmMatchedPct(null);
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) {
          setLoadingFilm(false);
        }
      });
    return () => {
      ctrl.abort();
      safeRevoke(createdUrl);
    };
  }, [
    activeFilmTarget,
    activePalette,
    chokePx,
    cleanupPx,
    halftoneEnabled,
    halftoneLpi,
    jobId,
    organizationId,
    paletteSignature,
    showUnderbaseFilm,
    viewMode,
  ]);

  async function inspectNormalizedCoords(xNorm: number, yNorm: number) {
    setSamplePin({ xNorm, yNorm });
    setSampling(true);
    setSampleError(null);
    try {
      const sample = await sampleArtworkPixel(organizationId, jobId, sourceAsset.id, {
        x_norm: xNorm,
        y_norm: yNorm,
        palette_id: activePalette?.id ?? null,
      });
      setPixelSample(sample);
    } catch (err) {
      setSampleError(
        err instanceof ApiClientError ? err.message : "Unable to inspect pixel at this location."
      );
    } finally {
      setSampling(false);
    }
  }

  function handleCanvasPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (zoomLevel <= 1 || event.button !== 0) {
      return;
    }
    if (typeof event.currentTarget.setPointerCapture === "function") {
      try {
        event.currentTarget.setPointerCapture(event.pointerId);
      } catch {
        // Synthetic test events may omit active pointerId registration.
      }
    }
    dragStateRef.current = {
      active: true,
      startX: event.clientX,
      startY: event.clientY,
      origX: panOffset.x,
      origY: panOffset.y,
      moved: false,
    };
  }

  function handleCanvasPointerMove(event: PointerEvent<HTMLDivElement>) {
    const drag = dragStateRef.current;
    if (!drag || !drag.active || zoomLevel <= 1) {
      return;
    }
    const dx = event.clientX - drag.startX;
    const dy = event.clientY - drag.startY;
    if (!drag.moved && Math.hypot(dx, dy) > 4) {
      drag.moved = true;
    }
    if (drag.moved) {
      setPanOffset({ x: drag.origX + dx, y: drag.origY + dy });
    }
  }

  function handleCanvasPointerUp(event: PointerEvent<HTMLDivElement>) {
    const drag = dragStateRef.current;
    if (drag?.moved) {
      suppressNextClickRef.current = true;
    }
    dragStateRef.current = null;
    if (typeof event.currentTarget.releasePointerCapture === "function") {
      try {
        event.currentTarget.releasePointerCapture(event.pointerId);
      } catch {
        // Ignore if pointer was not captured.
      }
    }
  }

  async function handleInspectPixelClick(event: MouseEvent<HTMLDivElement>) {
    if (suppressNextClickRef.current) {
      suppressNextClickRef.current = false;
      return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) {
      return;
    }
    const xNorm = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    const yNorm = Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height));
    await inspectNormalizedCoords(xNorm, yNorm);
  }

  async function handlePinColourClick(colour: {
    hex_value: string;
    rgb_r?: number;
    rgb_g?: number;
    rgb_b?: number;
    display_name?: string | null;
  }) {
    if (!onPinColourToPalette || pinningHex) {
      return;
    }
    setPinningHex(colour.hex_value);
    try {
      await onPinColourToPalette(colour);
    } finally {
      setPinningHex(null);
    }
  }

  async function handleDownloadZip() {
    if (!activePalette || exportingZip) {
      return;
    }
    setExportingZip(true);
    try {
      const blob = await fetchAuthorizedFileBlob(
        getPaletteExportZipUrl(organizationId, jobId, activePalette.id, cleanupPx, chokePx)
      );
      triggerBlobDownload(blob, `${activePalette.name.toLowerCase().replace(/\s+/g, "_")}.zip`);
    } catch (err) {
      setSampleError(
        err instanceof ApiClientError ? err.message : "Unable to build separation ZIP package."
      );
    } finally {
      setExportingZip(false);
    }
  }

  async function handleDownloadSvg(entry: PaletteEntryItem) {
    if (!activePalette || exportingSvgId) {
      return;
    }
    setExportingSvgId(entry.id);
    try {
      const blob = await fetchAuthorizedFileBlob(
        getPalettePlateSvgUrl(organizationId, jobId, activePalette.id, entry.id, cleanupPx)
      );
      triggerBlobDownload(
        blob,
        `${entry.entry_key}_${entry.display_name.toLowerCase().replace(/\s+/g, "_")}.svg`
      );
    } catch (err) {
      setSampleError(
        err instanceof ApiClientError ? err.message : "Unable to vectorize colour plate SVG."
      );
    } finally {
      setExportingSvgId(null);
    }
  }

  return (
    <section
      aria-label="Visual Colour Plate & Pixel Inspector"
      className="min-w-0 space-y-3 rounded-md border border-border-subtle bg-subtle/40 p-3.5"
    >
      <div className="flex min-w-0 flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-0.5">
          <h4 className="text-xs font-semibold uppercase tracking-wider text-muted">
            Interactive Plate Separation & Pixel Inspector
          </h4>
          <p className="text-xs text-muted">
            Click anywhere on the original image for 5×5 loupe & ink lookup, compare plates, or
            inspect B&W screen films.
          </p>
        </div>

        {activePalette && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            loading={exportingZip}
            onClick={() => void handleDownloadZip()}
          >
            Download Plates ZIP
          </Button>
        )}
      </div>

      {/* Scrollable single-row accessible tablist (WCAG-compliant active indicator + no wrapping chaos) */}
      <div role="tablist" aria-label="Separation viewer mode" className="ts-inspector-tablist">
        <button
          type="button"
          role="tab"
          aria-selected={viewMode === "original"}
          onClick={() => setViewMode("original")}
          className="ts-inspector-tab"
        >
          Original
        </button>
        {activePalette && (
          <>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "composite"}
              onClick={() => setViewMode("composite")}
              className="ts-inspector-tab"
            >
              Quantized Preview
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "split"}
              onClick={() => setViewMode("split")}
              className="ts-inspector-tab"
            >
              Side-by-Side
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "heatmap"}
              onClick={() => setViewMode("heatmap")}
              className="ts-inspector-tab"
            >
              Error Heatmap (ΔE)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "grid"}
              onClick={() => setViewMode("grid")}
              className="ts-inspector-tab"
            >
              All Plates Grid ({activePalette.entries.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "film"}
              onClick={() => setViewMode("film")}
              className="ts-inspector-tab"
            >
              Film Positive (B&W)
            </button>
          </>
        )}
      </div>

      {activePalette && (
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded border border-border-subtle bg-surface px-3 py-2 text-xs">
          <div className="flex min-w-0 flex-wrap items-center gap-3">
            <div className="flex items-center gap-1.5">
              <label htmlFor="plate-cleanup-select" className="font-medium text-ink">
                Speckle cleanup:
              </label>
              <select
                id="plate-cleanup-select"
                value={cleanupPx}
                onChange={(e) => setCleanupPx(Number(e.target.value))}
                className="ts-select min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
              >
                <option value={0}>Raw (0 px)</option>
                <option value={16}>Light (16 px)</option>
                <option value={48}>Medium (48 px)</option>
                <option value={96}>Smooth (96 px)</option>
              </select>
            </div>

            {(viewMode === "composite" || viewMode === "split" || viewMode === "grid") && (
              <div className="flex items-center gap-1.5">
                <label htmlFor="garment-backdrop-select" className="font-medium text-ink">
                  Garment backdrop:
                </label>
                <select
                  id="garment-backdrop-select"
                  value={backdrop}
                  onChange={(e) => setBackdrop(e.target.value as GarmentBackdrop)}
                  className="ts-select min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
                >
                  <option value="checker">Checkerboard</option>
                  <option value="ivory">White Cotton (#FAF9F5)</option>
                  <option value="navy">Navy Fabric (#18366F)</option>
                </select>
              </div>
            )}

            {(viewMode === "grid" || viewMode === "film") && (
              <div className="flex items-center gap-1.5">
                <label htmlFor="underbase-choke-select" className="font-medium text-ink">
                  Underbase choke:
                </label>
                <select
                  id="underbase-choke-select"
                  value={chokePx}
                  onChange={(e) => setChokePx(Number(e.target.value))}
                  className="ts-select min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
                >
                  <option value={0}>0 px</option>
                  <option value={1}>1 px</option>
                  <option value={2}>2 px</option>
                  <option value={3}>3 px</option>
                </select>
              </div>
            )}

            {(viewMode === "original" ||
              viewMode === "composite" ||
              viewMode === "split" ||
              viewMode === "heatmap") && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-medium text-ink">Zoom:</span>
                {([1, 2, 4] as const).map((level) => (
                  <button
                    key={level}
                    type="button"
                    aria-pressed={zoomLevel === level}
                    onClick={() => {
                      setZoomLevel(level);
                      if (level === 1) {
                        setPanOffset({ x: 0, y: 0 });
                      }
                    }}
                    className={cn(
                      "min-h-[44px] rounded border px-2.5 text-xs font-medium transition-colors",
                      zoomLevel === level
                        ? "border-accent bg-accent-solid text-white"
                        : "border-border bg-surface text-ink hover:bg-subtle"
                    )}
                  >
                    {level === 1 ? "Fit" : `${level * 100}%`}
                  </button>
                ))}
                {zoomLevel > 1 && (panOffset.x !== 0 || panOffset.y !== 0) && (
                  <button
                    type="button"
                    onClick={() => setPanOffset({ x: 0, y: 0 })}
                    className="min-h-[44px] rounded border border-border bg-surface px-2.5 text-xs text-muted hover:text-ink"
                  >
                    Reset Pan
                  </button>
                )}
              </div>
            )}

            {((inspectedEntry && (viewMode === "original" || viewMode === "split")) ||
              viewMode === "heatmap") && (
              <div className="flex items-center gap-2">
                <label htmlFor="overlay-opacity-range" className="font-medium text-ink">
                  Overlay Opacity ({overlayOpacity}%):
                </label>
                <div className="w-28">
                  <input
                    id="overlay-opacity-range"
                    type="range"
                    min={0}
                    max={100}
                    step={5}
                    value={overlayOpacity}
                    aria-label="Plate overlay opacity"
                    aria-valuetext={`${overlayOpacity}%`}
                    style={
                      {
                        "--control-value": String(overlayOpacity),
                        "--attr-min": "0",
                        "--attr-max": "100",
                      } as CSSProperties
                    }
                    onChange={(e) => setOverlayOpacity(Number(e.target.value))}
                    className="ts-range"
                  />
                </div>
              </div>
            )}
          </div>

          {inspectedEntry ? (
            <div className="flex flex-wrap items-center gap-2">
              <span
                data-colour-swatch="true"
                className="ts-colour-swatch inline-block h-3.5 w-3.5 rounded border border-border-strong"
                style={{ backgroundColor: inspectedEntry.hex_value }}
              />
              <span className="font-medium text-ink">
                Plate: {inspectedEntry.display_name} ({inspectedEntry.hex_value})
              </span>
              {plateMatchedPct !== null && (
                <Badge variant="accent" monospace>
                  {plateMatchedPct.toFixed(2)}% preview match
                </Badge>
              )}
              <Button
                type="button"
                size="sm"
                variant="outline"
                loading={exportingSvgId === inspectedEntry.id}
                onClick={() => void handleDownloadSvg(inspectedEntry)}
              >
                SVG
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => onSelectEntryForPlate(null)}
              >
                Clear Plate
              </Button>
            </div>
          ) : (
            <span className="text-muted">
              Tip: click <strong>Inspect Plate</strong> or open <strong>All Plates Grid</strong>.
            </span>
          )}
        </div>
      )}

      {/* VIEW: Original / Composite / Side-by-Side / CIEDE2000 Error Heatmap */}
      {(viewMode === "original" ||
        viewMode === "composite" ||
        viewMode === "split" ||
        viewMode === "heatmap") && (
        <div className="space-y-3">
          {viewMode === "heatmap" && activePalette && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-border-subtle bg-surface px-3 py-2.5 text-xs">
              <div className="flex flex-wrap items-center gap-3 text-muted">
                <span>
                  Mean ΔE00:{" "}
                  <strong className="font-mono text-ink">
                    {inventory?.mean_delta_e !== undefined
                      ? inventory.mean_delta_e.toFixed(2)
                      : "—"}
                  </strong>
                </span>
                <span>
                  Within Tolerance (≤ 12 ΔE):{" "}
                  <strong className="font-mono text-ink">
                    {inventory?.coverage_within_tolerance_percent !== undefined
                      ? `${inventory.coverage_within_tolerance_percent.toFixed(1)}%`
                      : heatmapTolPct !== null
                        ? `${heatmapTolPct.toFixed(1)}%`
                        : "—"}
                  </strong>
                </span>
                {inventory?.p95_delta_e !== undefined && (
                  <span>
                    95th Pct ΔE00:{" "}
                    <strong className="font-mono text-ink">
                      {inventory.p95_delta_e.toFixed(2)}
                    </strong>
                  </span>
                )}
              </div>

              {inventory?.worst_hotspot_hex && (
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    data-colour-swatch="true"
                    className="ts-colour-swatch h-4 w-4 rounded border border-border-strong"
                    style={{ backgroundColor: inventory.worst_hotspot_hex }}
                  />
                  <span className="text-muted">
                    Hotspot:{" "}
                    <strong className="font-mono text-ink">{inventory.worst_hotspot_hex}</strong>
                    {inventory.worst_hotspot_delta_e !== null &&
                    inventory.worst_hotspot_delta_e !== undefined
                      ? ` (ΔE00 ${inventory.worst_hotspot_delta_e.toFixed(1)})`
                      : ""}
                  </span>
                  {inventory.worst_hotspot_x_norm !== null &&
                    inventory.worst_hotspot_x_norm !== undefined &&
                    inventory.worst_hotspot_y_norm !== null &&
                    inventory.worst_hotspot_y_norm !== undefined && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          void inspectNormalizedCoords(
                            inventory.worst_hotspot_x_norm!,
                            inventory.worst_hotspot_y_norm!
                          )
                        }
                      >
                        Inspect Hotspot
                      </Button>
                    )}
                  {canEditPalette && onPinColourToPalette && (
                    <Button
                      type="button"
                      size="sm"
                      variant="primary"
                      loading={pinningHex === inventory.worst_hotspot_hex}
                      onClick={() =>
                        void handlePinColourClick({
                          hex_value: inventory.worst_hotspot_hex!,
                        })
                      }
                    >
                      Add Hotspot Colour
                    </Button>
                  )}
                </div>
              )}
            </div>
          )}

          <div
            className={cn(
              "grid gap-3",
              viewMode === "split" && activePalette ? "md:grid-cols-2" : "grid-cols-1"
            )}
          >
            {(viewMode === "original" || viewMode === "split" || viewMode === "heatmap") && (
              <div className="min-w-0 space-y-1.5 rounded border border-border-subtle bg-surface p-2.5">
                <div className="flex items-center justify-between gap-2 text-xs text-muted">
                  <span className="font-medium text-ink">
                    {viewMode === "heatmap"
                      ? "CIEDE2000 Error Heatmap (Red = missed tint · Click hotspot to recover)"
                      : inspectedEntry
                        ? `Source + "${inspectedEntry.display_name}" Plate`
                        : "Source + Eyedropper"}
                  </span>
                  <span>
                    {sampling
                      ? "Sampling…"
                      : loadingHeatmap && viewMode === "heatmap"
                        ? "Computing ΔE00 heatmap…"
                        : zoomLevel > 1
                          ? "Drag to pan · Click pixel to sample"
                          : "Click pixel to sample"}
                  </span>
                </div>

                <div
                  className="ts-canvas-surface flex min-h-[220px] items-center justify-center overflow-hidden rounded border border-border-subtle p-2"
                  style={{ touchAction: zoomLevel > 1 ? "none" : "auto" }}
                >
                  {origUrl ? (
                    <div
                      role="button"
                      tabIndex={0}
                      aria-label="Inspect exact pixel colour on source artwork"
                      data-tip="Click a point to read its exact colour and the screen it belongs to. Drag to pan when zoomed in."
                      onPointerDown={handleCanvasPointerDown}
                      onPointerMove={handleCanvasPointerMove}
                      onPointerUp={handleCanvasPointerUp}
                      onPointerCancel={handleCanvasPointerUp}
                      onClick={(e) => void handleInspectPixelClick(e)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          void inspectNormalizedCoords(0.5, 0.5);
                        }
                      }}
                      style={{
                        transform: `translate(${panOffset.x}px, ${panOffset.y}px) scale(${zoomLevel})`,
                        transformOrigin: "center center",
                      }}
                      className={cn(
                        "relative inline-block select-none focus:outline-none focus:ring-2 focus:ring-accent",
                        zoomLevel > 1 ? "cursor-grab active:cursor-grabbing" : "cursor-crosshair"
                      )}
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={origUrl}
                        alt={`Source artwork ${sourceAsset.original_filename}`}
                        draggable={false}
                        className="block max-h-[360px] max-w-full w-auto object-contain"
                      />
                      {viewMode === "heatmap" && heatmapUrl ? (
                        /* eslint-disable-next-line @next/next/no-img-element */
                        <img
                          src={heatmapUrl}
                          alt="CIEDE2000 colour error heatmap overlay"
                          draggable={false}
                          style={{ opacity: overlayOpacity / 100 }}
                          className="pointer-events-none absolute inset-0 h-full w-full object-contain"
                        />
                      ) : (
                        inspectedEntry &&
                        plateOverlayUrl && (
                          /* eslint-disable-next-line @next/next/no-img-element */
                          <img
                            src={plateOverlayUrl}
                            alt={`Highlighted plate overlay for ${inspectedEntry.display_name}`}
                            draggable={false}
                            style={{ opacity: overlayOpacity / 100 }}
                            className="pointer-events-none absolute inset-0 h-full w-full object-contain"
                          />
                        )
                      )}
                      {samplePin && (
                        <span
                          aria-hidden="true"
                          style={{
                            left: `${samplePin.xNorm * 100}%`,
                            top: `${samplePin.yNorm * 100}%`,
                          }}
                          className="pointer-events-none absolute h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-transparent shadow-[0_0_0_2px_rgba(24,54,111,0.95)]"
                        />
                      )}
                    </div>
                  ) : (
                    <span className="text-xs text-muted">
                      {loadingPlate ? "Rendering plate overlay…" : "Preview unavailable"}
                    </span>
                  )}
                </div>
              </div>
            )}

            {(viewMode === "composite" || viewMode === "split") && activePalette && (
              <div className="min-w-0 space-y-1.5 rounded border border-border-subtle bg-surface p-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                  <span className="font-medium text-ink">
                    Reduced Composite ({activePalette.entries.filter((e) => e.is_selected).length}{" "}
                    active plates)
                  </span>
                  <div className="flex items-center gap-2">
                    {inventory?.validation && (
                      <Badge
                        variant={
                          inventory.validation.quality_status === "failed"
                            ? "danger"
                            : inventory.validation.quality_status === "warning"
                              ? "warning"
                              : "success"
                        }
                      >
                        {inventory.validation.quality_status === "failed"
                          ? "Quality Check Failed"
                          : inventory.validation.quality_status === "warning"
                            ? "Tight Palette"
                            : "Validated"}
                      </Badge>
                    )}
                    {loadingComposite && <span>Rendering…</span>}
                  </div>
                </div>

                {inventory?.validation &&
                  (inventory.validation.issues.length > 0 ||
                    inventory.validation.quality_status !== "passed") && (
                    <div
                      role="status"
                      className={cn(
                        "flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-1.5 text-[11px]",
                        inventory.validation.quality_status === "failed"
                          ? "border-status-dangerBorder bg-status-dangerBg text-status-dangerText"
                          : "border-status-warningBorder bg-status-warningBg text-status-warningText"
                      )}
                    >
                      <div className="space-y-0.5">
                        {inventory.validation.issues.slice(0, 2).map((issue) => (
                          <p key={issue.code} className="font-medium">
                            {issue.message}
                          </p>
                        ))}
                        {inventory.validation.missing_opaque_pixels > 0 ||
                        inventory.validation.plate_composite_desync_pixels > 0 ? (
                          <p className="font-mono opacity-90">
                            Missing opaque: {inventory.validation.missing_opaque_pixels} · Desync:{" "}
                            {inventory.validation.plate_composite_desync_pixels}
                          </p>
                        ) : null}
                      </div>
                      {onIncreaseTargetColours &&
                        inventory.validation.recommended_target_colours && (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="min-h-[44px] bg-surface text-ink"
                            onClick={() =>
                              onIncreaseTargetColours(
                                inventory.validation!.recommended_target_colours!
                              )
                            }
                          >
                            Use {inventory.validation.recommended_target_colours} plates
                          </Button>
                        )}
                    </div>
                  )}

                <div
                  className={cn(
                    "flex min-h-[220px] items-center justify-center overflow-hidden rounded p-2 transition-colors",
                    backdropClass(backdrop)
                  )}
                >
                  {compUrl ? (
                    <div
                      className="relative inline-block"
                      style={{
                        transform: `translate(${panOffset.x}px, ${panOffset.y}px) scale(${zoomLevel})`,
                        transformOrigin: "center center",
                      }}
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={compUrl}
                        alt={`Quantized palette composite for ${activePalette.name}`}
                        draggable={false}
                        className="block max-h-[360px] max-w-full w-auto object-contain"
                      />
                      {inspectedEntry && plateOverlayUrl && (
                        /* eslint-disable-next-line @next/next/no-img-element */
                        <img
                          src={plateOverlayUrl}
                          alt={`Plate isolation for ${inspectedEntry.display_name}`}
                          draggable={false}
                          style={{ opacity: overlayOpacity / 100 }}
                          className="pointer-events-none absolute inset-0 h-full w-full object-contain"
                        />
                      )}
                    </div>
                  ) : (
                    <span className="rounded bg-surface/90 px-2.5 py-1 text-xs font-medium text-ink shadow-sm">
                      {loadingComposite
                        ? "Building reduced preview…"
                        : "Composite preview loading…"}
                    </span>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* VIEW: All Plates Contact Sheet Grid */}
      {viewMode === "grid" && activePalette && (
        <div className="space-y-3">
          {inventory && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-border-subtle bg-surface px-3 py-2 text-xs">
              <span className="text-muted">
                Aligned Grid:{" "}
                <strong className="font-mono text-ink">
                  {inventory.image_width} × {inventory.image_height} px
                </strong>{" "}
                · Underbase ({chokePx} px choke):{" "}
                <strong className="font-mono text-ink">
                  {inventory.underbase_coverage_percent.toFixed(2)}%
                </strong>
              </span>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  setShowUnderbaseFilm(true);
                  setViewMode("film");
                }}
              >
                Inspect White Underbase Film
              </Button>
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {activePalette.entries.map((entry, idx) => {
              const plateMetric = inventory?.plates.find((p) => p.swatch_id === entry.id);
              const thumbUrl = gridCutoutUrls[entry.id];
              const isSelectedPlate = inspectedEntryId === entry.id;
              return (
                <div
                  key={entry.id}
                  className={cn(
                    "flex flex-col justify-between gap-2 rounded-md border bg-surface p-2.5",
                    isSelectedPlate ? "border-accent ring-1 ring-accent" : "border-border-subtle"
                  )}
                >
                  <div className="flex items-start justify-between gap-2 text-xs">
                    <div className="flex min-w-0 items-center gap-2">
                      <span
                        data-colour-swatch="true"
                        className="ts-colour-swatch h-4 w-4 shrink-0 rounded border border-border-strong"
                        style={{ backgroundColor: entry.hex_value }}
                      />
                      <div className="min-w-0">
                        <p className="truncate font-semibold text-ink">
                          #{idx + 1} {entry.display_name}
                        </p>
                        <p className="font-mono text-[11px] text-muted">
                          {entry.hex_value} · {entry.coverage_percent.toFixed(1)}%
                        </p>
                      </div>
                    </div>
                    {!entry.is_selected && <Badge variant="neutral">Excluded</Badge>}
                  </div>

                  <div
                    className={cn(
                      "flex aspect-[4/3] items-center justify-center rounded border border-border-subtle p-1.5",
                      backdropClass(backdrop)
                    )}
                  >
                    {thumbUrl ? (
                      /* eslint-disable-next-line @next/next/no-img-element */
                      <img
                        src={thumbUrl}
                        alt={`Cutout separation plate for ${entry.display_name}`}
                        className="max-h-full max-w-full object-contain"
                      />
                    ) : (
                      <span className="rounded bg-surface/90 px-2 py-0.5 text-[11px] font-medium text-ink shadow-sm">
                        Rendering plate…
                      </span>
                    )}
                  </div>

                  {plateMetric && (
                    <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] text-muted">
                      <span>{plateMetric.island_count} islands</span>
                      {plateMetric.speckle_count > 0 && (
                        <Badge variant="warning">{plateMetric.speckle_count} speckles</Badge>
                      )}
                      {plateMetric.reference_code && (
                        <span className="font-mono">{plateMetric.reference_code}</span>
                      )}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button
                      type="button"
                      size="sm"
                      variant={isSelectedPlate ? "primary" : "outline"}
                      onClick={() => {
                        onSelectEntryForPlate(entry.id);
                        setShowUnderbaseFilm(false);
                        setViewMode("split");
                      }}
                    >
                      Isolate
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        onSelectEntryForPlate(entry.id);
                        setShowUnderbaseFilm(false);
                        setViewMode("film");
                      }}
                    >
                      Film B&W
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      loading={exportingSvgId === entry.id}
                      onClick={() => void handleDownloadSvg(entry)}
                    >
                      SVG
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* VIEW: Screen Burner B&W Film Positive */}
      {viewMode === "film" && activePalette && (
        <div className="space-y-2 rounded border border-border-subtle bg-surface p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                type="button"
                size="sm"
                variant={!showUnderbaseFilm ? "primary" : "outline"}
                onClick={() => setShowUnderbaseFilm(false)}
              >
                Ink Plate Film
              </Button>
              <Button
                type="button"
                size="sm"
                variant={showUnderbaseFilm ? "primary" : "outline"}
                onClick={() => setShowUnderbaseFilm(true)}
              >
                White Underbase Film
              </Button>
              {!showUnderbaseFilm && activePalette.entries.length > 0 && (
                <select
                  aria-label="Select colour plate for positive film"
                  value={activeFilmTarget?.id ?? ""}
                  onChange={(e) => onSelectEntryForPlate(e.target.value)}
                  className="ts-select min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
                >
                  {activePalette.entries.map((item, i) => (
                    <option key={item.id} value={item.id}>
                      Plate #{i + 1}: {item.display_name} ({item.hex_value})
                    </option>
                  ))}
                </select>
              )}

              <label className="flex min-h-[44px] cursor-pointer items-center gap-1.5 rounded border border-border bg-surface px-2.5 text-xs text-ink">
                <input
                  type="checkbox"
                  checked={halftoneEnabled}
                  onChange={(e) => setHalftoneEnabled(e.target.checked)}
                  className="ts-checkbox h-4 w-4"
                />
                <span>Halftone Screen (LPI)</span>
              </label>

              {halftoneEnabled && (
                <select
                  aria-label="Halftone screen LPI"
                  value={halftoneLpi}
                  onChange={(e) => setHalftoneLpi(Number(e.target.value))}
                  className="ts-select min-h-[44px] rounded border border-border bg-surface px-2 text-xs text-ink"
                >
                  <option value={35}>35 LPI</option>
                  <option value={45}>45 LPI</option>
                  <option value={55}>55 LPI</option>
                  <option value={65}>65 LPI</option>
                  <option value={85}>85 LPI</option>
                </select>
              )}
            </div>

            {filmMatchedPct !== null && (
              <Badge variant="accent" monospace>
                {showUnderbaseFilm ? "Underbase" : "Film ink"} area: {filmMatchedPct.toFixed(2)}%
              </Badge>
            )}
          </div>

          <div className="ts-canvas-surface flex min-h-[240px] items-center justify-center rounded border border-border-subtle p-3">
            {filmUrl ? (
              /* eslint-disable-next-line @next/next/no-img-element */
              <img
                src={filmUrl}
                alt={
                  showUnderbaseFilm
                    ? "White underbase B&W positive film"
                    : `B&W positive film for ${activeFilmTarget?.display_name ?? "plate"}`
                }
                className="block max-h-[380px] max-w-full w-auto object-contain shadow-sm"
              />
            ) : (
              <span className="text-xs font-medium text-slate-700">
                {loadingFilm ? "Rendering B&W film positive…" : "Select a swatch plate above."}
              </span>
            )}
          </div>
        </div>
      )}

      {sampleError && (
        <p role="alert" className="text-xs font-medium text-status-dangerText">
          {sampleError}
        </p>
      )}

      {pixelSample && (
        <div
          aria-live="polite"
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border bg-surface px-3.5 py-2.5 text-xs"
        >
          <div className="flex flex-wrap items-center gap-3">
            {/* 5x5 Magnified Pixel Loupe Grid (falls back to single swatch if absent) */}
            {pixelSample.loupe_grid && pixelSample.loupe_grid.length > 0 ? (
              <div
                aria-label="5 by 5 magnified pixel loupe"
                className="grid shrink-0 grid-cols-5 overflow-hidden rounded border border-border-strong"
                style={{ width: 55, height: 55 }}
              >
                {pixelSample.loupe_grid.map((row, ry) =>
                  row.map((cellHex, cx) => (
                    <span
                      key={`${ry}-${cx}`}
                      className={cn(
                        "ts-colour-swatch block h-full w-full",
                        ry === 2 && cx === 2 && "ring-2 ring-inset ring-[#B89A58]"
                      )}
                      style={{ backgroundColor: cellHex }}
                    />
                  ))
                )}
              </div>
            ) : (
              <span
                data-colour-swatch="true"
                className="ts-colour-swatch h-9 w-9 shrink-0 rounded border border-border-strong"
                style={{ backgroundColor: pixelSample.hex_value }}
              />
            )}

            <div className="min-w-0 space-y-0.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-ink">{pixelSample.suggested_name}</span>
                <Badge variant="neutral">{pixelSample.hue_family}</Badge>
                <span className="font-mono text-muted">
                  px ({pixelSample.pixel_x}, {pixelSample.pixel_y})
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono text-muted">
                <span className="font-semibold text-ink">{pixelSample.hex_value}</span>
                <span>
                  rgb({pixelSample.rgb_r}, {pixelSample.rgb_g}, {pixelSample.rgb_b})
                </span>
                {pixelSample.cmyk && pixelSample.cmyk.length === 4 && (
                  <span>cmyk({pixelSample.cmyk.join(", ")}%)</span>
                )}
                <span>
                  L*a*b* ({pixelSample.lab_l.toFixed(1)}, {pixelSample.lab_a.toFixed(1)},{" "}
                  {pixelSample.lab_b.toFixed(1)})
                </span>
              </div>
              {pixelSample.reference_code && (
                <p className="text-[11px] text-muted">
                  Studio Ref (approx.):{" "}
                  <strong className="text-ink">
                    {pixelSample.reference_code} · {pixelSample.reference_name}
                  </strong>{" "}
                  (ΔE00 {pixelSample.reference_delta_e?.toFixed(1)})
                </p>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {pixelSample.nearest_swatch_name && (
              <span className="text-muted">
                Nearest plate:{" "}
                <strong className="text-ink">{pixelSample.nearest_swatch_name}</strong> (
                {pixelSample.nearest_swatch_hex}
                {pixelSample.nearest_delta_e !== null
                  ? `, ΔE00 ${pixelSample.nearest_delta_e.toFixed(1)}`
                  : ""}
                )
              </span>
            )}
            {pixelSample.nearest_swatch_id && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => onSelectEntryForPlate(pixelSample.nearest_swatch_id)}
              >
                Highlight Plate
              </Button>
            )}
            {activePalette && canEditPalette && onPinColourToPalette && (
              <Button
                type="button"
                size="sm"
                variant="primary"
                loading={pinningHex === pixelSample.hex_value}
                onClick={() =>
                  void handlePinColourClick({
                    hex_value: pixelSample.hex_value,
                    rgb_r: pixelSample.rgb_r,
                    rgb_g: pixelSample.rgb_g,
                    rgb_b: pixelSample.rgb_b,
                    display_name: pixelSample.suggested_name,
                  })
                }
              >
                Pin & Lock Colour as Plate
              </Button>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
