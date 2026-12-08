/** Outline points for the rectangle and ellipse selections of the screen editor's lasso. */

export type BoxShape = "rect" | "ellipse";

/**
 * The polygon of a rectangle or ellipse dragged from `from` to `to` (image pixels). With
 * `constrain` (Shift held) it becomes a square or circle. An ellipse gets a vertex about every
 * 3 px of its outline (24 to 256, a multiple of 4), fine enough that the filled area is a smooth curve.
 */
export function boxSelectionPolygon(
  from: readonly [number, number],
  to: readonly [number, number],
  shape: BoxShape,
  constrain = false
): [number, number][] {
  let dx = to[0] - from[0];
  let dy = to[1] - from[1];
  if (constrain) {
    const m = Math.max(Math.abs(dx), Math.abs(dy));
    dx = (dx < 0 ? -1 : 1) * m;
    dy = (dy < 0 ? -1 : 1) * m;
  }
  const x0 = Math.min(from[0], from[0] + dx);
  const x1 = Math.max(from[0], from[0] + dx);
  const y0 = Math.min(from[1], from[1] + dy);
  const y1 = Math.max(from[1], from[1] + dy);
  if (x1 - x0 < 1 || y1 - y0 < 1) {
    return [];
  }
  if (shape === "rect") {
    return [
      [x0, y0],
      [x1, y0],
      [x1, y1],
      [x0, y1],
    ];
  }
  const cx = (x0 + x1) / 2;
  const cy = (y0 + y1) / 2;
  const rx = (x1 - x0) / 2;
  const ry = (y1 - y0) / 2;
  // a multiple of 4, so the leftmost, rightmost, top and bottom points touch the drag box
  const n = Math.min(256, Math.max(24, 4 * Math.ceil((Math.PI * (rx + ry)) / 12)));
  return Array.from({ length: n }, (_, i): [number, number] => {
    const t = (i / n) * Math.PI * 2;
    return [cx + rx * Math.cos(t), cy + ry * Math.sin(t)];
  });
}
