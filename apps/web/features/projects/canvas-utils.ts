/**
 * Pure affine coordinate-transform and stroke optimization utilities for the Phase 9
 * Separation Plate Viewer & Editor canvas (`SRS FR-EDIT-002`, `FR-EDIT-012`).
 */

export interface ImagePointResult {
  x: number;
  y: number;
  inBounds: boolean;
}

export interface ViewportRectLike {
  left: number;
  top: number;
  width: number;
  height: number;
}

export function clampNumber(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) {
    return min;
  }
  return Math.min(max, Math.max(min, value));
}

/**
 * Compute uniform fit-to-screen zoom factor preserving canvas aspect ratio at origin `(0, 0)`.
 */
export function computeFitZoom(
  viewportWidth: number,
  viewportHeight: number,
  canvasWidth: number,
  canvasHeight: number,
  paddingPx = 24
): number {
  if (canvasWidth <= 0 || canvasHeight <= 0) {
    return 1;
  }
  const availW = Math.max(64, viewportWidth - paddingPx * 2);
  const availH = Math.max(64, viewportHeight - paddingPx * 2);
  const raw = Math.min(availW / canvasWidth, availH / canvasHeight);
  return clampNumber(raw, 0.1, 16);
}

/**
 * Center a zoomed canvas cleanly inside a viewport container while keeping top-left alignment exact.
 */
export function centerCanvasInViewport(
  viewportWidth: number,
  viewportHeight: number,
  canvasWidth: number,
  canvasHeight: number,
  zoom: number
): { panX: number; panY: number } {
  const scaledW = canvasWidth * zoom;
  const scaledH = canvasHeight * zoom;
  return {
    panX: Math.round((viewportWidth - scaledW) / 2),
    panY: Math.round((viewportHeight - scaledH) / 2),
  };
}

/**
 * Adjust pan offset so the pixel directly beneath `(localX, localY)` stays stationary across zoom.
 */
export function zoomAroundPoint(
  currentZoom: number,
  nextZoom: number,
  panX: number,
  panY: number,
  localX: number,
  localY: number
): { zoom: number; panX: number; panY: number } {
  const safeCurrent = currentZoom > 0 ? currentZoom : 1;
  const safeNext = clampNumber(nextZoom, 0.1, 16);
  const imgX = (localX - panX) / safeCurrent;
  const imgY = (localY - panY) / safeCurrent;
  return {
    zoom: safeNext,
    panX: localX - imgX * safeNext,
    panY: localY - imgY * safeNext,
  };
}

/**
 * Map browser pointer coordinates cleanly into integer image-space `[0..canvasW-1, 0..canvasH-1]`
 * compensating for viewport pan and zoom transforms.
 */
export function screenToImagePoint(
  clientX: number,
  clientY: number,
  viewportRect: ViewportRectLike,
  zoom: number,
  panX: number,
  panY: number,
  canvasWidth: number,
  canvasHeight: number
): ImagePointResult {
  const safeZoom = zoom > 0 ? zoom : 1;
  const rawImgX = (clientX - viewportRect.left - panX) / safeZoom;
  const rawImgY = (clientY - viewportRect.top - panY) / safeZoom;
  const inBounds = rawImgX >= 0 && rawImgY >= 0 && rawImgX < canvasWidth && rawImgY < canvasHeight;
  return {
    x: Math.min(Math.max(0, Math.floor(rawImgX)), Math.max(0, canvasWidth - 1)),
    y: Math.min(Math.max(0, Math.floor(rawImgY)), Math.max(0, canvasHeight - 1)),
    inBounds,
  };
}

/**
 * Downsample high-frequency pointer streams while preserving start/end points cleanly.
 */
export function simplifyStrokePoints(
  points: readonly [number, number][],
  minDistancePx = 0.75,
  maxPoints = 1500
): [number, number][] {
  const first = points[0];
  if (!first || points.length <= 1) {
    return points.map((p) => [p[0], p[1]]);
  }
  const filtered: [number, number][] = [[first[0], first[1]]];
  for (let i = 1; i < points.length; i++) {
    const prev = filtered[filtered.length - 1];
    const curr = points[i];
    if (!prev || !curr) {
      continue;
    }
    if (
      Math.hypot(curr[0] - prev[0], curr[1] - prev[1]) >= minDistancePx ||
      i === points.length - 1
    ) {
      filtered.push([curr[0], curr[1]]);
    }
  }
  if (filtered.length <= maxPoints) {
    return filtered;
  }
  // Uniform stride keeping final endpoint exact
  const stride = Math.ceil(filtered.length / maxPoints);
  const strided: [number, number][] = [];
  for (let i = 0; i < filtered.length - 1; i += stride) {
    const item = filtered[i];
    if (item) {
      strided.push(item);
    }
  }
  const last = filtered[filtered.length - 1];
  if (last) {
    strided.push(last);
  }
  return strided;
}
