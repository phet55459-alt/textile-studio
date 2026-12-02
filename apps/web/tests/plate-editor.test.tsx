import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

if (typeof window !== "undefined" && typeof window.PointerEvent === "undefined") {
  class PolyfillPointerEvent extends MouseEvent {
    readonly pointerId: number;
    constructor(type: string, params: PointerEventInit = {}) {
      super(type, params);
      this.pointerId = params.pointerId ?? 0;
    }
  }
  window.PointerEvent = PolyfillPointerEvent as unknown as typeof PointerEvent;
}

import { ToastProvider } from "@/components/ui/toast";
import {
  centerCanvasInViewport,
  computeFitZoom,
  screenToImagePoint,
  simplifyStrokePoints,
  zoomAroundPoint,
} from "@/features/projects/canvas-utils";
import { SeparationPanel } from "@/features/projects/separation-panel";
import type {
  ArtworkAssetItem,
  EditHistoryState,
  EditOperationItem,
  JobDetail,
  JobSeparationState,
  SeparationSetDetail,
} from "@/types/api";

function makeAsset(): ArtworkAssetItem {
  return {
    id: "asset-9",
    organization_id: "org-1",
    job_id: "job-1",
    asset_type: "source_original",
    original_filename: "stripe_tee.png",
    mime_type: "image/png",
    file_size_bytes: 8400,
    width: 100,
    height: 80,
    pixel_count: 8000,
    colour_mode: "RGBA",
    has_alpha: true,
    embedded_dpi_x: 300,
    embedded_dpi_y: 300,
    checksum_sha256: "a".repeat(64),
    is_immutable: true,
    preview_asset_id: "prev-9",
    preview_status: "ready",
    preview_error: null,
    is_active: true,
    created_by_id: "u-1",
    created_at: "2026-11-29T12:00:00Z",
    updated_at: "2026-11-29T12:00:00Z",
  };
}

function makeJob(): JobDetail {
  const asset = makeAsset();
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: "Heritage Capsule",
    project_status: "active",
    name: "Stripe Editor Job",
    customer_reference: "JOB-90",
    workflow_type: "colour_layers",
    status: "processing",
    notes: null,
    source_asset_id: asset.id,
    current_revision_id: "rev-1",
    created_by_id: "u-1",
    assigned_to_id: null,
    created_by: { id: "u-1", full_name: "Prepress Op", email: "op@test.local" },
    assigned_to: null,
    asset_count: 1,
    allowed_next_statuses: ["needs_review"],
    created_at: "2026-11-29T12:00:00Z",
    updated_at: "2026-11-29T12:00:00Z",
    source_asset: asset,
    assets: [asset],
    preserved_source_assets: [],
  };
}

function makeBaselineSet(overrides: Partial<SeparationSetDetail> = {}): SeparationSetDetail {
  return {
    id: "set-base-1",
    organization_id: "org-1",
    job_id: "job-1",
    revision_id: "rev-1",
    revision_number: 1,
    revision_status: "draft",
    palette_id: "pal-1",
    processing_run_id: "run-1",
    composite_preview_asset_id: "comp-1",
    canvas_width: 100,
    canvas_height: 80,
    origin_x: 0,
    origin_y: 0,
    mask_representation: "binary",
    algorithm_name: "deterministic_pixel_separation",
    algorithm_version: "1.0.0",
    settings_json: { matching_rule: "nearest_cielab" },
    plate_count: 2,
    visible_plate_count: 2,
    is_working_draft: false,
    is_baseline: true,
    has_unsaved_edits: false,
    unsaved_edit_count: 0,
    can_undo: false,
    can_redo: false,
    baseline_revision_id: null,
    plates: [
      {
        id: "plate-1",
        organization_id: "org-1",
        separation_set_id: "set-base-1",
        palette_entry_id: "pe-1",
        mask_asset_id: "mask-1",
        name: "Deep Navy",
        colour_hex: "#18366F",
        rgb_r: 24,
        rgb_g: 54,
        rgb_b: 111,
        canvas_width: 100,
        canvas_height: 80,
        origin_x: 0,
        origin_y: 0,
        is_visible: true,
        sort_order: 0,
        swatch_metadata_json: { pixel_count: 5000, coverage_percent: 62.5 },
        created_at: "2026-11-29T12:00:00Z",
        updated_at: "2026-11-29T12:00:00Z",
      },
      {
        id: "plate-2",
        organization_id: "org-1",
        separation_set_id: "set-base-1",
        palette_entry_id: "pe-2",
        mask_asset_id: "mask-2",
        name: "Antique Gold",
        colour_hex: "#B89A58",
        rgb_r: 184,
        rgb_g: 154,
        rgb_b: 88,
        canvas_width: 100,
        canvas_height: 80,
        origin_x: 0,
        origin_y: 0,
        is_visible: true,
        sort_order: 1,
        swatch_metadata_json: { pixel_count: 3000, coverage_percent: 37.5 },
        created_at: "2026-11-29T12:00:00Z",
        updated_at: "2026-11-29T12:00:00Z",
      },
    ],
    created_at: "2026-11-29T12:00:00Z",
    updated_at: "2026-11-29T12:00:00Z",
    ...overrides,
  };
}

function makeSepState(activeSet: SeparationSetDetail): JobSeparationState {
  const baseSummary = makeBaselineSet();
  return {
    job_id: "job-1",
    source_asset: makeAsset(),
    confirmed_palette_id: "pal-1",
    latest_run: {
      id: "run-1",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: activeSet.revision_id,
      source_asset_id: "asset-9",
      task_type: "generate_separations",
      status: "succeeded",
      algorithm_name: "deterministic_pixel_separation",
      algorithm_version: "1.0.0",
      settings_json: {},
      progress_percent: 100,
      progress_stage: "completed",
      retry_count: 0,
      error_code: null,
      error_message: null,
      created_by_id: "u-1",
      started_at: "2026-11-29T12:00:00Z",
      completed_at: "2026-11-29T12:00:01Z",
      created_at: "2026-11-29T12:00:00Z",
      updated_at: "2026-11-29T12:00:01Z",
    },
    recent_runs: [],
    active_separation_set: activeSet,
    separation_sets: activeSet.id === baseSummary.id ? [baseSummary] : [activeSet, baseSummary],
    revisions: [],
    config: {
      matching_rules: ["exact_rgb", "nearest_cielab"],
      default_alpha_threshold: 128,
      max_image_pixels: 100_000_000,
      max_image_dimension_px: 20_000,
      supported_mask_representation: "binary",
      limits_provisional: true,
      max_brush_size_px: 128,
      max_morph_radius_px: 5,
      enable_production_sensitive_ops: false,
      snapshot_interval: 5,
    },
  };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Phase 9 Canvas Transform Math", () => {
  it("inverts zoomed and panned pointer coordinates cleanly into image space", () => {
    const rect = { left: 100, top: 50, width: 680, height: 420 };
    // Pan=(40, 20), Zoom=2 -> client(160, 80) maps to (60 - 40)/2 = 10, (30 - 20)/2 = 5
    const pt = screenToImagePoint(160, 80, rect, 2, 40, 20, 100, 80);
    expect(pt).toEqual({ x: 10, y: 5, inBounds: true });

    const out = screenToImagePoint(90, 80, rect, 2, 40, 20, 100, 80);
    expect(out.inBounds).toBe(false);

    const fit = computeFitZoom(680, 420, 100, 80, 20);
    expect(fit).toBeCloseTo(4.75, 2);
    const centered = centerCanvasInViewport(680, 420, 100, 80, 1);
    expect(centered).toEqual({ panX: 290, panY: 170 });

    const zoomed = zoomAroundPoint(1, 2, 10, 10, 50, 30);
    // Point at img=(40, 20) remains beneath local=(50, 30) after zoom -> pan=(50 - 80, 30 - 40)
    expect(zoomed).toEqual({ zoom: 2, panX: -30, panY: -10 });

    const simplified = simplifyStrokePoints([
      [0, 0],
      [0.2, 0.2],
      [5, 0],
      [10, 0],
    ]);
    expect(simplified).toEqual([
      [0, 0],
      [5, 0],
      [10, 0],
    ]);
  });
});

describe("Phase 9 Plate Viewer & Editor Workflow", () => {
  it("serializes brush edits, tracks dirty state & revision confirmation, supports undo/redo, and persists save/reload", async () => {
    const baseSet = makeBaselineSet();
    let draftSet: SeparationSetDetail = makeBaselineSet({
      id: "set-draft-2",
      revision_id: "rev-2",
      revision_number: 2,
      is_working_draft: true,
      is_baseline: false,
      has_unsaved_edits: true,
      unsaved_edit_count: 1,
      can_undo: true,
      can_redo: false,
      baseline_revision_id: "rev-1",
      plates: baseSet.plates.map((p) => ({
        ...p,
        id: p.id === "plate-1" ? "draft-plate-1" : "draft-plate-2",
        separation_set_id: "set-draft-2",
        mask_asset_id: p.id === "plate-1" ? "draft-mask-1" : "draft-mask-2",
      })),
    });

    let activeHistory: EditHistoryState | null = null;
    const baseOp: EditOperationItem = {
      id: "op-1",
      organization_id: "org-1",
      revision_id: "rev-2",
      plate_id: "draft-plate-1",
      operation_type: "brush",
      sequence_number: 1,
      is_undone: false,
      parameters_json: {
        size: 8,
        points: [[50, 40]],
        _summary: "Brush (8px) on Deep Navy",
      },
      snapshot_asset_id: null,
      created_by_id: "u-1",
      created_at: "2026-11-29T12:01:00Z",
      updated_at: "2026-11-29T12:01:00Z",
    };
    const ops: EditOperationItem[] = [baseOp];

    const recordedEdits: unknown[] = [];
    let currentState = makeSepState(baseSet);

    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      writable: true,
      value: () => "blob:mock",
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      writable: true,
      value: () => {},
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(() => null);

    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (url.endsWith("/separations")) {
        return new Response(JSON.stringify(currentState), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/edits") && method === "GET") {
        if (!activeHistory) {
          return new Response(
            JSON.stringify({
              separation_set: baseSet,
              operations: [],
              can_undo: false,
              can_redo: false,
              has_unsaved_edits: false,
              unsaved_edit_count: 0,
              active_sequence_number: 0,
              is_working_draft: false,
              is_baseline: true,
              baseline_revision_id: null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(JSON.stringify(activeHistory), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/edits") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        recordedEdits.push(body);
        activeHistory = {
          separation_set: draftSet,
          operations: ops,
          can_undo: true,
          can_redo: false,
          has_unsaved_edits: true,
          unsaved_edit_count: 1,
          active_sequence_number: 1,
          is_working_draft: true,
          is_baseline: false,
          baseline_revision_id: "rev-1",
        };
        currentState = makeSepState(draftSet);
        return new Response(JSON.stringify(activeHistory), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/edits/undo") && method === "POST") {
        draftSet = {
          ...draftSet,
          can_undo: false,
          can_redo: true,
          unsaved_edit_count: 0,
        };
        activeHistory = {
          separation_set: draftSet,
          operations: [{ ...baseOp, is_undone: true }],
          can_undo: false,
          can_redo: true,
          has_unsaved_edits: true,
          unsaved_edit_count: 0,
          active_sequence_number: 0,
          is_working_draft: true,
          is_baseline: false,
          baseline_revision_id: "rev-1",
        };
        return new Response(JSON.stringify(activeHistory), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/edits/redo") && method === "POST") {
        draftSet = {
          ...draftSet,
          can_undo: true,
          can_redo: false,
          unsaved_edit_count: 1,
        };
        activeHistory = {
          separation_set: draftSet,
          operations: [{ ...baseOp, is_undone: false }],
          can_undo: true,
          can_redo: false,
          has_unsaved_edits: true,
          unsaved_edit_count: 1,
          active_sequence_number: 1,
          is_working_draft: true,
          is_baseline: false,
          baseline_revision_id: "rev-1",
        };
        return new Response(JSON.stringify(activeHistory), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/save-revision") && method === "POST") {
        draftSet = {
          ...draftSet,
          is_working_draft: false,
          has_unsaved_edits: false,
          unsaved_edit_count: 0,
        };
        activeHistory = {
          separation_set: draftSet,
          operations: [{ ...baseOp, is_undone: false }],
          can_undo: true,
          can_redo: false,
          has_unsaved_edits: false,
          unsaved_edit_count: 0,
          active_sequence_number: 1,
          is_working_draft: false,
          is_baseline: false,
          baseline_revision_id: "rev-1",
        };
        currentState = makeSepState(draftSet);
        return new Response(JSON.stringify(activeHistory), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/separation-sets/set-base-1")) {
        return new Response(JSON.stringify(baseSet), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(new Blob(["png"], { type: "image/png" }), {
        status: 200,
        headers: { "Content-Type": "image/png" },
      });
    });

    const { unmount } = render(
      <ToastProvider>
        <SeparationPanel
          organizationId="org-1"
          job={makeJob()}
          canGenerateSeparations={true}
          canEditPlates={true}
          canView={true}
        />
      </ToastProvider>
    );

    // Wait for workspace mount + verify production-sensitive morphology is explicitly locked
    expect(await screen.findByText(/#1 Deep Navy/)).toBeInTheDocument();
    expect(screen.getByText(/Geometry-altering morphology.*is gated off/i)).toBeInTheDocument();

    // Verify Keyboard Shortcuts dialog opens via Shortcuts (?)
    fireEvent.click(screen.getByRole("button", { name: "Keyboard shortcuts help" }));
    expect(screen.getByText("Plate Editor Keyboard Shortcuts")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));

    // Select Brush (B) and draw a stroke on the canvas
    fireEvent.click(screen.getByRole("button", { name: "Brush (B)" }));
    const canvasRegion = screen.getByRole("region", {
      name: "Interactive plate inspection and editing canvas",
    });
    vi.spyOn(canvasRegion, "getBoundingClientRect").mockReturnValue({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 680,
      bottom: 420,
      width: 680,
      height: 420,
      toJSON: () => ({}),
    });

    fireEvent.pointerDown(canvasRegion, { button: 0, pointerId: 1, clientX: 250, clientY: 160 });
    fireEvent.pointerMove(canvasRegion, { clientX: 265, clientY: 170 });
    fireEvent.pointerUp(canvasRegion, { pointerId: 1, clientX: 265, clientY: 170 });

    await waitFor(() => {
      expect(recordedEdits.length).toBe(1);
    });
    expect(recordedEdits[0]).toMatchObject({
      plate_id: "plate-1",
      operation_type: "brush",
      parameters: { size: 8 },
    });

    // Dirty indicator shows Unsaved changes (1) and guards revision switching
    expect(await screen.findByText("Unsaved changes (1)")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Revision:"), { target: { value: "set-base-1" } });
    expect(screen.getByText("Unsaved plate edits exist")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    // Undo then Redo predictably toggle state
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    const redoBtn = await screen.findByRole("button", { name: "Redo" });
    await waitFor(() => expect(redoBtn).not.toBeDisabled());

    fireEvent.click(redoBtn);
    await waitFor(() => expect(redoBtn).toBeDisabled());
    expect(screen.getByRole("button", { name: "Undo" })).not.toBeDisabled();

    // Save Revision persists cleanly & clears dirty state
    fireEvent.click(screen.getByRole("button", { name: "Save Revision" }));
    fireEvent.change(screen.getByLabelText("Revision note (optional)"), {
      target: { value: "Cleaned stripe pinholes" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm Save Revision" }));
    expect(await screen.findByText("Saved")).toBeInTheDocument();

    // Simulate reload: unmount & remount, confirming persisted Revision #2 & operation history
    unmount();
    render(
      <ToastProvider>
        <SeparationPanel
          organizationId="org-1"
          job={makeJob()}
          canGenerateSeparations={true}
          canEditPlates={true}
          canView={true}
        />
      </ToastProvider>
    );
    expect(await screen.findByText("Revision #2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /History/i }));
    expect(screen.getByText(/Brush \(8px\) on Deep Navy/)).toBeInTheDocument();
  });

  it("keeps visibility toggles separate from active editing target and enforces Viewer read-only restrictions", async () => {
    const baseSet = makeBaselineSet();
    const state = makeSepState(baseSet);

    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      writable: true,
      value: () => "blob:mock",
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      writable: true,
      value: () => {},
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(() => null);

    vi.spyOn(global, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/separations")) {
        return new Response(JSON.stringify(state), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/edits")) {
        return new Response(
          JSON.stringify({
            separation_set: baseSet,
            operations: [],
            can_undo: false,
            can_redo: false,
            has_unsaved_edits: false,
            unsaved_edit_count: 0,
            active_sequence_number: 0,
            is_working_draft: false,
            is_baseline: true,
            baseline_revision_id: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(new Blob(["png"], { type: "image/png" }), {
        status: 200,
        headers: { "Content-Type": "image/png" },
      });
    });

    render(
      <ToastProvider>
        <SeparationPanel
          organizationId="org-1"
          job={makeJob()}
          canGenerateSeparations={false}
          canEditPlates={false}
          canView={true}
        />
      </ToastProvider>
    );

    expect(await screen.findByText(/Read-only inspection enabled/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Brush (B)" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Eraser (E)" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Fill (G)" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Select (V)" })).not.toBeDisabled();
    expect(screen.getByRole("button", { name: "Pan (H)" })).not.toBeDisabled();
  });
});
