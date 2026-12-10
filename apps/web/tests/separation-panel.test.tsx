import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import { SeparationPanel } from "@/features/projects/separation-panel";
import type {
  ArtworkAssetItem,
  JobDetail,
  JobSeparationState,
  ProcessingRunItem,
  SeparationSetDetail,
} from "@/types/api";

function makeSourceAsset(): ArtworkAssetItem {
  return {
    id: "asset-sep-1",
    organization_id: "org-1",
    job_id: "job-1",
    asset_type: "source_original",
    original_filename: "paisley_print.png",
    mime_type: "image/png",
    file_size_bytes: 12000,
    width: 40,
    height: 20,
    pixel_count: 800,
    colour_mode: "RGBA",
    has_alpha: true,
    embedded_dpi_x: 300,
    embedded_dpi_y: 300,
    checksum_sha256: "b".repeat(64),
    is_immutable: true,
    preview_asset_id: "prev-1",
    preview_status: "ready",
    preview_error: null,
    is_active: true,
    created_by_id: "u-1",
    created_at: "2026-11-29T10:00:00Z",
    updated_at: "2026-11-29T10:00:00Z",
  };
}

function makeJob(): JobDetail {
  const asset = makeSourceAsset();
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: "Silk Run",
    project_status: "active",
    name: "Phase 8 Print",
    customer_reference: "JOB-80",
    workflow_type: "colour_layers",
    status: "processing",
    notes: null,
    source_asset_id: asset.id,
    current_revision_id: "rev-2",
    created_by_id: "u-1",
    assigned_to_id: null,
    created_by: { id: "u-1", full_name: "Prepress Op", email: "op@test.local" },
    assigned_to: null,
    asset_count: 1,
    allowed_next_statuses: ["needs_review"],
    created_at: "2026-11-29T10:00:00Z",
    updated_at: "2026-11-29T10:00:00Z",
    source_asset: asset,
    assets: [asset],
    preserved_source_assets: [],
  };
}

function makeSepSet(overrides: Partial<SeparationSetDetail> = {}): SeparationSetDetail {
  return {
    id: "set-2",
    organization_id: "org-1",
    job_id: "job-1",
    revision_id: "rev-2",
    revision_number: 2,
    revision_status: "draft",
    palette_id: "pal-confirmed-1",
    processing_run_id: "run-sep-1",
    composite_preview_asset_id: "comp-asset-2",
    canvas_width: 40,
    canvas_height: 20,
    origin_x: 0,
    origin_y: 0,
    mask_representation: "binary",
    algorithm_name: "deterministic_pixel_separation",
    algorithm_version: "1.0.0",
    settings_json: { matching_rule: "nearest_cielab" },
    plate_count: 2,
    visible_plate_count: 2,
    created_at: "2026-11-29T11:00:00Z",
    updated_at: "2026-11-29T11:00:00Z",
    plates: [
      {
        id: "plate-1",
        organization_id: "org-1",
        separation_set_id: "set-2",
        palette_entry_id: "entry-1",
        mask_asset_id: "mask-1",
        name: "Deep Indigo",
        colour_hex: "#18366F",
        rgb_r: 24,
        rgb_g: 54,
        rgb_b: 111,
        canvas_width: 40,
        canvas_height: 20,
        origin_x: 0,
        origin_y: 0,
        is_visible: true,
        sort_order: 0,
        swatch_metadata_json: { pixel_count: 400, coverage_percent: 50.0 },
        created_at: "2026-11-29T11:00:00Z",
        updated_at: "2026-11-29T11:00:00Z",
      },
      {
        id: "plate-2",
        organization_id: "org-1",
        separation_set_id: "set-2",
        palette_entry_id: "entry-2",
        mask_asset_id: "mask-2",
        name: "Antique Gold",
        colour_hex: "#B89A58",
        rgb_r: 184,
        rgb_g: 154,
        rgb_b: 88,
        canvas_width: 40,
        canvas_height: 20,
        origin_x: 0,
        origin_y: 0,
        is_visible: true,
        sort_order: 1,
        swatch_metadata_json: { pixel_count: 400, coverage_percent: 50.0 },
        created_at: "2026-11-29T11:00:00Z",
        updated_at: "2026-11-29T11:00:00Z",
      },
    ],
    ...overrides,
  };
}

function makeSepState(overrides: Partial<JobSeparationState> = {}): JobSeparationState {
  return {
    job_id: "job-1",
    source_asset: makeSourceAsset(),
    confirmed_palette_id: "pal-confirmed-1",
    latest_run: null,
    recent_runs: [],
    active_separation_set: null,
    separation_sets: [],
    revisions: [],
    config: {
      matching_rules: ["exact_rgb", "nearest_cielab"],
      default_alpha_threshold: 128,
      max_image_pixels: 100000000,
      max_image_dimension_px: 20000,
      supported_mask_representation: "binary",
      limits_provisional: true,
    },
    ...overrides,
  };
}

describe("Phase 8 SeparationPanel Workflow", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("blocks separation cleanly until a confirmed palette exists", async () => {
    vi.spyOn(global, "fetch").mockResolvedValue(
      new Response(JSON.stringify(makeSepState({ confirmed_palette_id: null })), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );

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

    expect(await screen.findByText(/Confirmed palette required/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate Separation Plates" })).toBeDisabled();
  });

  it("supports queued progress, cancellation, retry recovery, composite/plate inspection, visibility toggle, and revision switching", async () => {
    const requestedUrls: string[] = [];
    const postedBodies: Array<Record<string, unknown>> = [];
    let currentRun: ProcessingRunItem | null = null;
    let currentSet: SeparationSetDetail | null = null;
    let phase: "idle" | "queued" | "cancelled" | "succeeded" | "hidden" = "idle";

    const rev1Set = makeSepSet({
      id: "set-1",
      revision_id: "rev-1",
      revision_number: 1,
      composite_preview_asset_id: "comp-asset-1",
      plate_count: 1,
      visible_plate_count: 1,
      plates: [makeSepSet().plates[0]!],
    });
    const rev2Set = makeSepSet();

    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      requestedUrls.push(url);

      if (url.endsWith("/separations") && method === "GET") {
        return new Response(
          JSON.stringify(
            makeSepState({
              latest_run: currentRun,
              active_separation_set: currentSet,
              separation_sets: currentSet ? [currentSet, rev1Set] : [],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }

      if (url.endsWith("/separations") && method === "POST") {
        postedBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
        phase = "queued";
        currentRun = {
          id: "run-sep-1",
          organization_id: "org-1",
          job_id: "job-1",
          revision_id: null,
          source_asset_id: "asset-sep-1",
          task_type: "generate_separations",
          status: "queued",
          algorithm_name: "deterministic_pixel_separation",
          algorithm_version: "1.0.0",
          settings_json: {},
          progress_percent: 0,
          progress_stage: "queued",
          retry_count: 0,
          error_code: null,
          error_message: null,
          created_by_id: "u-1",
          started_at: null,
          completed_at: null,
          created_at: "2026-11-29T11:00:00Z",
          updated_at: "2026-11-29T11:00:00Z",
        };
        return new Response(JSON.stringify(currentRun), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.endsWith("/runs/run-sep-1/cancel") && method === "POST") {
        phase = "cancelled";
        currentRun = { ...currentRun!, status: "cancelled", progress_stage: "cancelled" };
        return new Response(JSON.stringify(currentRun), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.endsWith("/runs/run-sep-1/retry") && method === "POST") {
        phase = "succeeded";
        currentRun = {
          ...currentRun!,
          status: "succeeded",
          progress_percent: 100,
          progress_stage: "completed",
          retry_count: 1,
        };
        currentSet = rev2Set;
        return new Response(JSON.stringify(currentRun), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.endsWith("/plates/plate-1") && method === "PATCH") {
        phase = "hidden";
        const body = JSON.parse(String(init?.body ?? "{}")) as { is_visible?: boolean };
        currentSet = makeSepSet({
          composite_preview_asset_id: "comp-asset-2-hidden",
          visible_plate_count: body.is_visible === false ? 1 : 2,
          plates: rev2Set.plates.map((p) =>
            p.id === "plate-1" ? { ...p, is_visible: Boolean(body.is_visible) } : p
          ),
        });
        return new Response(JSON.stringify(currentSet), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.endsWith("/separation-sets/set-1") && method === "GET") {
        return new Response(JSON.stringify(rev1Set), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.includes("/composite") || url.includes("/mask")) {
        return new Response(new Blob(["png"], { type: "image/png" }), {
          status: 200,
          headers: { "Content-Type": "image/png" },
        });
      }

      return new Response(JSON.stringify({ phase }), { status: 404 });
    });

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

    // Choose exact_rgb & 5.0 ΔE cutoff then generate
    const ruleSelect = await screen.findByLabelText("Pixel-to-Palette Matching Rule");
    fireEvent.change(ruleSelect, { target: { value: "exact_rgb" } });
    fireEvent.change(screen.getByLabelText("Colour Distance Cutoff (Tolerance)"), {
      target: { value: "5.0" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate Separation Plates" }));

    expect(
      await screen.findByRole("progressbar", { name: "Separation generation progress" })
    ).toBeInTheDocument();
    expect(postedBodies[0]).toMatchObject({
      palette_id: "pal-confirmed-1",
      matching_rule: "exact_rgb",
      tolerance_delta_e: 5,
      ignore_transparent: true,
    });

    // Cancel queued run cleanly
    fireEvent.click(screen.getByRole("button", { name: "Cancel Run" }));
    const retryBtn = await screen.findByRole("button", { name: "Retry Separation" });

    // Retry succeeds and shows Rev #2 + aligned 40x20 plates + binary mask/composite
    fireEvent.click(retryBtn);
    expect(await screen.findByText(/#1 Deep Indigo/)).toBeInTheDocument();
    expect(screen.getByText("40 × 20 px")).toBeInTheDocument();
    expect(screen.getByText(/origin \(0, 0\)/)).toBeInTheDocument();

    // Toggle visibility of Deep Indigo plate -> updates composite URL v=comp-asset-2-hidden
    fireEvent.click(screen.getByRole("button", { name: "Hide Deep Indigo" }));
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes("v=comp-asset-2-hidden"))).toBe(true);
    });

    // Switch back to Rev #1 cleanly
    fireEvent.change(screen.getByLabelText("Revision:"), { target: { value: "set-1" } });
    await waitFor(() => {
      expect(screen.queryByText(/#2 Antique Gold/)).not.toBeInTheDocument();
    });
  });

  it("hides generation and visibility mutation triggers from Viewer roles", async () => {
    vi.spyOn(global, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/separations")) {
        return new Response(
          JSON.stringify(
            makeSepState({
              active_separation_set: makeSepSet(),
              separation_sets: [makeSepSet()],
            })
          ),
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

    expect(await screen.findByText(/#1 Deep Indigo/)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Generate Separation Plates" })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Hide Deep Indigo" })).not.toBeInTheDocument();
  });

  it("defaults to 1-bit rotary screens with a 4px minimum feature and persists custom choices", async () => {
    const postedBodies: Array<Record<string, unknown>> = [];
    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/separations") && method === "GET") {
        return new Response(
          JSON.stringify(
            makeSepState({
              confirmed_palette_analysis_mode: "quantized",
              config: {
                matching_rules: ["exact_rgb", "nearest_cielab"],
                default_alpha_threshold: 128,
                max_image_pixels: 100000000,
                max_image_dimension_px: 20000,
                supported_mask_representation: "binary",
                supported_mask_representations: ["binary", "grayscale"],
                supported_min_speckle_px: [0, 2, 4, 8, 16],
                default_min_speckle_px: 4,
                limits_provisional: true,
              },
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/separations") && method === "POST") {
        postedBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
        return new Response(
          JSON.stringify({
            id: "run-soft-1",
            organization_id: "org-1",
            job_id: "job-1",
            revision_id: null,
            source_asset_id: "asset-sep-1",
            task_type: "generate_separations",
            status: "queued",
            algorithm_name: "deterministic_pixel_separation",
            algorithm_version: "2.1.0",
            settings_json: {},
            progress_percent: 0,
            progress_stage: "queued",
            retry_count: 0,
            error_code: null,
            error_message: null,
            created_by_id: "u-1",
            started_at: null,
            completed_at: null,
            created_at: "2026-12-04T06:00:00Z",
            updated_at: "2026-12-04T06:00:00Z",
          }),
          { status: 202, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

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

    const edgeSelect = (await screen.findByLabelText(
      "Screen Output Mode"
    )) as HTMLSelectElement;
    const speckleSelect = screen.getByLabelText("Minimum Engravable Feature") as HTMLSelectElement;
    const ruleSelect = screen.getByLabelText("Pixel-to-Palette Matching Rule") as HTMLSelectElement;
    expect(edgeSelect.value).toBe("binary");
    expect(speckleSelect.value).toBe("4");
    expect(edgeSelect.getAttribute("aria-describedby")).toBeTruthy();
    expect(speckleSelect.getAttribute("aria-describedby")).toBeTruthy();

    // Operator opts into soft-edge preview masks with fine cleanup
    fireEvent.change(edgeSelect, { target: { value: "grayscale" } });
    fireEvent.change(speckleSelect, { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Generate Separation Plates" }));

    await waitFor(() => {
      expect(postedBodies.length).toBe(1);
    });
    expect(postedBodies[0]).toMatchObject({
      matching_rule: "nearest_cielab",
      mask_representation: "grayscale",
      min_speckle_px: 2,
    });

    // Switching to exact_rgb locks and normalizes UI + submitted values to binary & 0 px
    fireEvent.change(ruleSelect, { target: { value: "exact_rgb" } });
    expect(edgeSelect.disabled).toBe(true);
    expect(speckleSelect.disabled).toBe(true);
    expect(edgeSelect.value).toBe("binary");
    expect(speckleSelect.value).toBe("0");

    fireEvent.click(screen.getByRole("button", { name: "Generate Separation Plates" }));
    await waitFor(() => {
      expect(postedBodies.length).toBe(2);
    });
    expect(postedBodies[1]).toMatchObject({
      matching_rule: "exact_rgb",
      mask_representation: "binary",
      min_speckle_px: 0,
    });
  });
});
