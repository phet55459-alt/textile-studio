import { describe, expect, it } from "vitest";

import { boxSelectionPolygon } from "@/features/studio/selection-shapes";

describe("boxSelectionPolygon", () => {
  it("returns the four corners of a rectangle dragged in any direction", () => {
    const corners = [
      [10, 5],
      [30, 5],
      [30, 25],
      [10, 25],
    ];
    expect(boxSelectionPolygon([10, 5], [30, 25], "rect")).toEqual(corners);
    expect(boxSelectionPolygon([30, 25], [10, 5], "rect")).toEqual(corners);
  });

  it("makes a square or circle with Shift, growing towards the drag", () => {
    expect(boxSelectionPolygon([50, 50], [40, 20], "rect", true)).toEqual([
      [20, 20],
      [50, 20],
      [50, 50],
      [20, 50],
    ]);
    const circle = boxSelectionPolygon([0, 0], [40, 10], "ellipse", true);
    for (const [x, y] of circle) {
      expect(Math.hypot(x - 20, y - 20)).toBeCloseTo(20, 6);
    }
  });

  it("samples an ellipse finely enough for a smooth outline, within its box", () => {
    const pts = boxSelectionPolygon([0, 0], [200, 100], "ellipse");
    expect(pts.length).toBeGreaterThanOrEqual(150);
    expect(pts.length).toBeLessThanOrEqual(256);
    expect(Math.min(...pts.map((p) => p[0]))).toBeCloseTo(0, 6);
    expect(Math.max(...pts.map((p) => p[0]))).toBeCloseTo(200, 6);
    expect(Math.max(...pts.map((p) => p[1]))).toBeCloseTo(100, 1);
    expect(boxSelectionPolygon([0, 0], [6, 4], "ellipse")).toHaveLength(24);
  });

  it("ignores a click or a drag thinner than one pixel", () => {
    expect(boxSelectionPolygon([5, 5], [5, 5], "rect")).toEqual([]);
    expect(boxSelectionPolygon([5, 5], [40, 5.5], "ellipse")).toEqual([]);
  });
});
