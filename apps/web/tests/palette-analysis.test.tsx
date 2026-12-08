import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import { PalettePanel } from "@/features/projects/palette-panel";
import type {
  ArtworkAssetItem,
  JobAnalysisState,
  JobDetail,
  PaletteDetail,
  ProcessingRunItem,
} from "@/types/api";

function makeAsset(overrides: Partial<ArtworkAssetItem> = {}): ArtworkAssetItem {
  return {
    id: "asset-1",
    organization_id: "org-1",
    job_id: "job-1",
    asset_type: "source_original",
    original_filename: "scarf_floral.png",
    mime_type: "image/png",
    file_size_bytes: 24576,
    width: 40,
    height: 20,
    pixel_count: 800,
    colour_mode: "RGBA",
    has_alpha: true,
    embedded_dpi_x: 300,
    embedded_dpi_y: 300,
    checksum_sha256: "a".repeat(64),
    is_immutable: true,
    preview_asset_id: "prev-1",
    preview_status: "ready",
    preview_error: null,
    is_active: true,
    created_by_id: "u-1",
    created_at: "2026-11-28T11:00:00Z",
    updated_at: "2026-11-28T11:00:00Z",
    ...overrides,
  };
}

function makeJob(withAsset = true): JobDetail {
  const asset = withAsset ? makeAsset() : null;
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: "Silk Collection",
    project_status: "active",
    name: "Paisley Master",
    customer_reference: "JOB-55",
    workflow_type: "colour_layers",
    status: "draft",
    notes: null,
    source_asset_id: asset?.id ?? null,
    current_revision_id: "rev-1",
    created_by_id: "u-1",
    assigned_to_id: null,
    created_by: { id: "u-1", full_name: "Asha Mehta", email: "asha@test.local" },
    assigned_to: null,
    asset_count: asset ? 1 : 0,
    allowed_next_statuses: ["processing", "needs_review", "archived"],
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T10:00:00Z",
    source_asset: asset,
    assets: asset ? [asset] : [],
    preserved_source_assets: [],
  };
}

function makePalette(overrides: Partial<PaletteDetail> = {}): PaletteDetail {
  return {
    id: "pal-1",
    organization_id: "org-1",
    job_id: "job-1",
    revision_id: null,
    processing_run_id: "run-1",
    source_asset_id: "asset-1",
    name: "Exact Artwork Palette",
    analysis_mode: "exact",
    algorithm_name: "deterministic_exact_histogram",
    algorithm_version: "1.0.0",
    settings_json: { mode: "exact", ignore_transparent: true },
    source_checksum_sha256: "a".repeat(64),
    target_colour_count: null,
    ignore_transparent: true,
    total_pixels: 800,
    analyzed_pixels: 800,
    transparent_pixels: 0,
    unique_colour_count: 3,
    is_confirmed: false,
    confirmed_at: null,
    confirmed_by_id: null,
    created_at: "2026-11-28T12:00:00Z",
    updated_at: "2026-11-28T12:00:00Z",
    entries: [
      {
        id: "entry-1",
        organization_id: "org-1",
        palette_id: "pal-1",
        entry_key: "c-001",
        display_name: "Colour 1",
        hex_value: "#18366F",
        rgb_r: 24,
        rgb_g: 54,
        rgb_b: 111,
        pixel_count: 400,
        coverage_percent: 50.0,
        origin_mode: "exact",
        is_selected: true,
        is_locked: false,
        sort_order: 0,
        created_at: "2026-11-28T12:00:00Z",
        updated_at: "2026-11-28T12:00:00Z",
      },
      {
        id: "entry-2",
        organization_id: "org-1",
        palette_id: "pal-1",
        entry_key: "c-002",
        display_name: "Colour 2",
        hex_value: "#B89A58",
        rgb_r: 184,
        rgb_g: 154,
        rgb_b: 88,
        pixel_count: 240,
        coverage_percent: 30.0,
        origin_mode: "exact",
        is_selected: true,
        is_locked: false,
        sort_order: 1,
        created_at: "2026-11-28T12:00:00Z",
        updated_at: "2026-11-28T12:00:00Z",
      },
      {
        id: "entry-3",
        organization_id: "org-1",
        palette_id: "pal-1",
        entry_key: "c-003",
        display_name: "Colour 3",
        hex_value: "#2E8B57",
        rgb_r: 46,
        rgb_g: 139,
        rgb_b: 87,
        pixel_count: 160,
        coverage_percent: 20.0,
        origin_mode: "exact",
        is_selected: true,
        is_locked: false,
        sort_order: 2,
        created_at: "2026-11-28T12:00:00Z",
        updated_at: "2026-11-28T12:00:00Z",
      },
    ],
    ...overrides,
  };
}

function makeState(overrides: Partial<JobAnalysisState> = {}): JobAnalysisState {
  return {
    job_id: "job-1",
    source_asset: makeAsset(),
    detected_unique_colours: 3,
    exceeds_exact_limit: false,
    latest_run: null,
    recent_runs: [],
    latest_palette: null,
    palettes: [],
    config: {
      max_exact_colours: 256,
      default_target_colours: 12,
      min_target_colours: 2,
      max_target_colours: 64,
      default_ignore_transparent: true,
      alpha_threshold: 1,
    },
    ...overrides,
  };
}

describe("Phase 7 Colour Analysis and Palette Panel", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows empty artwork guidance when no source file exists and enforces quantization warning notice", async () => {
    let activeState = makeState({ source_asset: null });
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/analysis")) {
        return new Response(JSON.stringify(activeState), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ detail: "Not found" }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      });
    });

    const { rerender } = render(
      <ToastProvider>
        <PalettePanel
          organizationId="org-1"
          job={makeJob(false)}
          canAnalyze={true}
          canView={true}
        />
      </ToastProvider>
    );

    expect(await screen.findByText("Source artwork required for analysis")).toBeInTheDocument();

    activeState = makeState();

    rerender(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={makeJob(true)} canAnalyze={true} canView={true} />
      </ToastProvider>
    );

    const quantRadio = await screen.findByRole("radio", {
      name: /Palette reduction \/ quantization/i,
    });
    fireEvent.click(quantRadio);

    expect(screen.getByText(/Appearance change notice:/)).toBeInTheDocument();
    expect(screen.getByLabelText("Target palette size")).toBeInTheDocument();
  });

  it("runs analysis, displays failed retry recovery, renders palette metadata, and executes edit/merge/reorder/remove", async () => {
    const failedRun: ProcessingRunItem = {
      id: "run-fail",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: null,
      source_asset_id: "asset-1",
      task_type: "analyze_palette",
      status: "failed",
      algorithm_name: "deterministic_exact_histogram",
      algorithm_version: "1.0.0",
      settings_json: { mode: "exact" },
      progress_percent: 45,
      progress_stage: "failed",
      retry_count: 0,
      error_code: "EXACT_COLOUR_LIMIT_EXCEEDED",
      error_message: "Artwork exceeds 256 colours; choose Quantized reduction.",
      created_by_id: "u-1",
      started_at: "2026-11-28T11:59:00Z",
      completed_at: "2026-11-28T11:59:02Z",
      created_at: "2026-11-28T11:59:00Z",
      updated_at: "2026-11-28T11:59:02Z",
    };

    const succeededRun: ProcessingRunItem = {
      ...failedRun,
      id: "run-1",
      status: "succeeded",
      error_code: null,
      error_message: null,
      progress_percent: 100,
      progress_stage: "completed",
      retry_count: 1,
    };

    let currentPalette = makePalette();
    let hasRetried = false;

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (method === "GET" && url.endsWith("/analysis")) {
        const state = hasRetried
          ? makeState({
              latest_run: succeededRun,
              latest_palette: currentPalette,
              palettes: [currentPalette],
            })
          : makeState({ latest_run: failedRun });
        return new Response(JSON.stringify(state), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (method === "POST" && url.endsWith("/processing-runs/run-fail/retry")) {
        hasRetried = true;
        return new Response(JSON.stringify(succeededRun), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (method === "PATCH" && url.endsWith("/palettes/pal-1/entries/entry-1")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        currentPalette = {
          ...currentPalette,
          entries: currentPalette.entries.map((entry) =>
            entry.id === "entry-1"
              ? {
                  ...entry,
                  display_name:
                    typeof body.display_name === "string" ? body.display_name : entry.display_name,
                  hex_value: typeof body.hex_value === "string" ? body.hex_value : entry.hex_value,
                }
              : entry
          ),
        };
        return new Response(JSON.stringify(currentPalette), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (method === "POST" && url.endsWith("/palettes/pal-1/reorder")) {
        const [first, second, third] = currentPalette.entries;
        if (first && second && third) {
          currentPalette = {
            ...currentPalette,
            entries: [
              { ...second, sort_order: 0 },
              { ...first, sort_order: 1 },
              { ...third, sort_order: 2 },
            ],
          };
        }
        return new Response(JSON.stringify(currentPalette), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (method === "POST" && url.endsWith("/palettes/pal-1/merge")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          entry_ids: string[];
          confirm: boolean;
        };
        expect(body.confirm).toBe(true);
        expect(body.entry_ids).toHaveLength(2);
        currentPalette = {
          ...currentPalette,
          entries: currentPalette.entries.slice(0, 2),
        };
        return new Response(JSON.stringify(currentPalette), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (method === "DELETE" && url.includes("/palettes/pal-1/entries/entry-2?confirm=true")) {
        currentPalette = {
          ...currentPalette,
          entries: currentPalette.entries.filter((entry) => entry.id !== "entry-2"),
        };
        return new Response(JSON.stringify(currentPalette), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      return new Response(JSON.stringify({}), { status: 404 });
    });

    const onActivityRefresh = vi.fn();
    render(
      <ToastProvider>
        <PalettePanel
          organizationId="org-1"
          job={makeJob(true)}
          canAnalyze={true}
          canView={true}
          onActivityRefresh={onActivityRefresh}
        />
      </ToastProvider>
    );

    // Failed run visible with error code & retry CTA
    expect(await screen.findByText(/EXACT_COLOUR_LIMIT_EXCEEDED/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry Failed Run" }));

    // Palette extracted + honest disclaimer displayed
    expect(await screen.findByText("Exact Artwork Palette")).toBeInTheDocument();
    expect(
      screen.getByText(/do not claim certified print inks or spot Pantone matches/i)
    ).toBeInTheDocument();
    expect(screen.getByText("#18366F")).toBeInTheDocument();
    expect(screen.getByText("rgb(24, 54, 111)")).toBeInTheDocument();

    // Edit first swatch name & HEX
    const [firstEditBtn] = screen.getAllByRole("button", { name: "Edit" });
    expect(firstEditBtn).toBeDefined();
    fireEvent.click(firstEditBtn!);
    fireEvent.change(screen.getByLabelText("Swatch display name"), {
      target: { value: "Royal Navy" },
    });
    fireEvent.change(screen.getByLabelText("HEX colour value"), {
      target: { value: "#112244" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save Swatch" }));

    expect(await screen.findByText("Royal Navy")).toBeInTheDocument();
    expect(screen.getByText("#112244")).toBeInTheDocument();

    // Reorder second entry up
    fireEvent.click(screen.getByRole("button", { name: "Move Colour 2 up" }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/palettes/pal-1/reorder"),
        expect.anything()
      );
    });

    // Merge 2 swatches via confirm dialog
    fireEvent.click(screen.getByLabelText("Select Royal Navy for merge"));
    fireEvent.click(screen.getByLabelText("Select Colour 2 for merge"));
    fireEvent.click(screen.getByRole("button", { name: "Merge Selected (2)" }));

    const mergeDialog = await screen.findByRole("dialog");
    fireEvent.click(within(mergeDialog).getByRole("button", { name: "Confirm Merge" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    // Remove second swatch via confirm dialog
    fireEvent.click(screen.getByRole("button", { name: "Remove Colour 2" }));
    const removeDialog = await screen.findByRole("dialog");
    fireEvent.click(within(removeDialog).getByRole("button", { name: "Remove Swatch" }));
    await waitFor(() => {
      expect(screen.queryByText("Colour 2")).not.toBeInTheDocument();
    });
    expect(onActivityRefresh).toHaveBeenCalled();
  });

  it("hides analysis triggers and swatch mutation actions for read-only Viewer roles", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify(
          makeState({
            latest_palette: makePalette(),
            palettes: [makePalette()],
          })
        ),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }
      )
    );

    render(
      <ToastProvider>
        <PalettePanel
          organizationId="org-1"
          job={makeJob(true)}
          canAnalyze={false}
          canView={true}
        />
      </ToastProvider>
    );

    expect(await screen.findByText("Exact Artwork Palette")).toBeInTheDocument();
    expect(screen.getByText("Read-only role")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Re-run Colour Analysis/i })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm Palette" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Merge Selected (0)" })).not.toBeInTheDocument();
  });

  it("executes Run Quantized (12 colours) with quantized mode and prevents duplicate error toasts on polling failures", async () => {
    const failedExactRun: ProcessingRunItem = {
      id: "run-exact-fail",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: null,
      source_asset_id: "asset-1",
      task_type: "analyze_palette",
      status: "failed",
      algorithm_name: "deterministic_exact_histogram",
      algorithm_version: "1.0.0",
      settings_json: { mode: "exact" },
      progress_percent: 45,
      progress_stage: "failed",
      retry_count: 0,
      error_code: "EXACT_COLOUR_LIMIT_EXCEEDED",
      error_message:
        "Artwork contains 42,327 unique colours, exceeding the Exact extraction limit of 256.",
      created_by_id: "u-1",
      started_at: "2026-11-28T11:59:00Z",
      completed_at: "2026-11-28T11:59:02Z",
      created_at: "2026-11-28T11:59:00Z",
      updated_at: "2026-11-28T11:59:02Z",
    };

    const queuedQuantRun: ProcessingRunItem = {
      ...failedExactRun,
      id: "run-quant-12",
      status: "queued",
      algorithm_name: "deterministic_cielab_kmeans",
      algorithm_version: "1.1.0",
      settings_json: { mode: "quantized", target_colour_count: 12 },
      progress_percent: 0,
      progress_stage: "queued",
      error_code: null,
      error_message: null,
      completed_at: null,
    };

    const quantPalette = makePalette({
      id: "pal-quant",
      name: "Quantized Palette (12 colours)",
      analysis_mode: "quantized",
      target_colour_count: 12,
      unique_colour_count: 42327,
    });

    const postedBodies: Array<Record<string, unknown>> = [];
    let phase: "initial_fail" | "quant_queued" | "quant_done" = "initial_fail";

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (method === "GET" && url.endsWith("/analysis")) {
        const state =
          phase === "initial_fail"
            ? makeState({
                detected_unique_colours: 42327,
                exceeds_exact_limit: true,
                latest_run: failedExactRun,
              })
            : phase === "quant_queued"
              ? makeState({
                  detected_unique_colours: 42327,
                  exceeds_exact_limit: true,
                  latest_run: queuedQuantRun,
                })
              : makeState({
                  detected_unique_colours: 42327,
                  exceeds_exact_limit: true,
                  latest_run: {
                    ...queuedQuantRun,
                    status: "succeeded",
                    progress_percent: 100,
                    progress_stage: "completed",
                  },
                  latest_palette: quantPalette,
                  palettes: [quantPalette],
                });
        return new Response(JSON.stringify(state), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (method === "POST" && url.endsWith("/jobs/job-1/analysis")) {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        postedBodies.push(parsed);
        phase = "quant_queued";
        return new Response(JSON.stringify(queuedQuantRun), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (method === "GET" && url.endsWith("/processing-runs/run-quant-12")) {
        phase = "quant_done";
        return new Response(
          JSON.stringify({
            ...queuedQuantRun,
            status: "succeeded",
            progress_percent: 100,
            progress_stage: "completed",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }

      return new Response(JSON.stringify({}), { status: 404 });
    });

    const onActivityRefresh = vi.fn();
    render(
      <ToastProvider>
        <PalettePanel
          organizationId="org-1"
          job={makeJob(true)}
          canAnalyze={true}
          canView={true}
          onActivityRefresh={onActivityRefresh}
        />
      </ToastProvider>
    );

    expect(await screen.findByText(/42,327 distinct colours/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry Failed Run" })).not.toBeInTheDocument();

    const runQuantBtn = screen.getByRole("button", { name: "Run Quantized (12 colours)" });
    fireEvent.click(runQuantBtn);

    await waitFor(() => {
      expect(postedBodies).toHaveLength(1);
    });
    expect(postedBodies[0]?.mode).toBe("quantized");
    expect(postedBodies[0]?.target_colour_count).toBe(12);
    expect(postedBodies[0]?.source_asset_id).toBe("asset-1");
    expect(postedBodies[0]?.ignore_transparent).toBe(true);

    expect(
      await screen.findByText("Quantized Palette (12 colours)", {}, { timeout: 2500 })
    ).toBeInTheDocument();
    expect(screen.queryByText(/EXACT_COLOUR_LIMIT_EXCEEDED/)).not.toBeInTheDocument();

    // Now test failing run polling across repeated re-renders emits only 1 error notification
    let failPollPhase: "queued" | "failed" = "queued";
    const failingExactQueued: ProcessingRunItem = {
      ...failedExactRun,
      id: "run-exact-poll-fail",
      status: "queued",
      progress_percent: 0,
      progress_stage: "queued",
      error_code: null,
      error_message: null,
      completed_at: null,
    };

    vi.restoreAllMocks();
    let pollCalls = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "GET" && url.endsWith("/analysis")) {
        return new Response(
          JSON.stringify(
            makeState({
              detected_unique_colours: 42327,
              exceeds_exact_limit: true,
              latest_run: failPollPhase === "queued" ? failingExactQueued : failedExactRun,
              latest_palette: quantPalette,
              palettes: [quantPalette],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (method === "POST" && url.endsWith("/jobs/job-1/analysis")) {
        failPollPhase = "queued";
        return new Response(JSON.stringify(failingExactQueued), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (method === "GET" && url.endsWith("/processing-runs/run-exact-poll-fail")) {
        pollCalls += 1;
        failPollPhase = "failed";
        return new Response(JSON.stringify({ ...failedExactRun, id: "run-exact-poll-fail" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    cleanup();
    const { rerender } = render(
      <ToastProvider>
        <PalettePanel
          organizationId="org-1"
          job={makeJob(true)}
          canAnalyze={true}
          canView={true}
          onActivityRefresh={() => onActivityRefresh()}
        />
      </ToastProvider>
    );
    expect(await screen.findByText("Quantized Palette (12 colours)")).toBeInTheDocument();

    // Intentionally switch to Exact mode and click Run while re-rendering parent inline callback
    fireEvent.click(screen.getByRole("radio", { name: /Exact colour extraction/i }));
    fireEvent.click(screen.getByRole("button", { name: "Re-run Colour Analysis (Exact)" }));

    // Simulate parent re-render with fresh inline onActivityRefresh arrow function during poll
    rerender(
      <ToastProvider>
        <PalettePanel
          organizationId="org-1"
          job={makeJob(true)}
          canAnalyze={true}
          canView={true}
          onActivityRefresh={() => onActivityRefresh()}
        />
      </ToastProvider>
    );

    const alerts = await screen.findAllByRole("alert", {}, { timeout: 2500 });
    expect(alerts.some((el) => /EXACT_COLOUR_LIMIT_EXCEEDED/.test(el.textContent ?? ""))).toBe(
      true
    );
    expect(pollCalls).toBe(1);
    const notifications = screen.getByRole("region", { name: "Notifications" });
    expect(
      within(notifications).getAllByText(/exceeding the Exact extraction limit/i)
    ).toHaveLength(1);
  });

  it("keeps Quantized mode sticky across re-renders/asset updates, sends full payload on 873-colour artwork, and clears prior Exact errors", async () => {
    const failed873Run: ProcessingRunItem = {
      id: "run-873-fail",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: null,
      source_asset_id: "asset-873",
      task_type: "analyze_palette",
      status: "failed",
      algorithm_name: "deterministic_exact_histogram",
      algorithm_version: "1.0.0",
      settings_json: { mode: "exact" },
      progress_percent: 35,
      progress_stage: "failed",
      retry_count: 0,
      error_code: "EXACT_COLOUR_LIMIT_EXCEEDED",
      error_message:
        "Artwork contains 873 unique colours, exceeding the Exact extraction limit of 256. Choose Quantized palette reduction and set a target palette size.",
      created_by_id: "u-1",
      started_at: "2026-11-28T13:00:00Z",
      completed_at: "2026-11-28T13:00:01Z",
      created_at: "2026-11-28T13:00:00Z",
      updated_at: "2026-11-28T13:00:01Z",
    };

    const succeeded873QuantRun: ProcessingRunItem = {
      ...failed873Run,
      id: "run-873-quant",
      status: "succeeded",
      algorithm_name: "deterministic_cielab_kmeans",
      algorithm_version: "1.1.0",
      settings_json: {
        mode: "quantized",
        target_colour_count: 12,
        source_asset_id: "asset-873-b",
        ignore_transparent: true,
        palette_name: "873 Screen Palette",
      },
      progress_percent: 100,
      progress_stage: "completed",
      error_code: null,
      error_message: null,
    };

    const quant873Palette = makePalette({
      id: "pal-873",
      processing_run_id: "run-873-quant",
      source_asset_id: "asset-873-b",
      name: "873 Screen Palette",
      analysis_mode: "quantized",
      target_colour_count: 12,
      unique_colour_count: 873,
    });

    const staleExactPalette = makePalette({
      id: "pal-old-exact",
      analysis_mode: "exact",
      name: "Old Exact Palette",
    });

    const postedBodies: Array<Record<string, unknown>> = [];
    let phase: "before_submit" | "after_submit" = "before_submit";

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (method === "GET" && url.endsWith("/analysis")) {
        const body =
          phase === "before_submit"
            ? makeState({
                source_asset: makeAsset({ id: "asset-873-b" }),
                detected_unique_colours: 873,
                exceeds_exact_limit: true,
                latest_run: failed873Run,
                latest_palette: staleExactPalette,
                palettes: [staleExactPalette],
              })
            : makeState({
                source_asset: makeAsset({ id: "asset-873-b" }),
                detected_unique_colours: 873,
                exceeds_exact_limit: true,
                latest_run: succeeded873QuantRun,
                latest_palette: quant873Palette,
                palettes: [quant873Palette, staleExactPalette],
              });
        return new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (method === "POST" && url.endsWith("/jobs/job-1/analysis")) {
        postedBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
        phase = "after_submit";
        return new Response(JSON.stringify(succeeded873QuantRun), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }

      return new Response(JSON.stringify({}), { status: 404 });
    });

    const initialJob: JobDetail = {
      ...makeJob(true),
      source_asset_id: "asset-873",
      source_asset: makeAsset({ id: "asset-873" }),
    };

    const { rerender } = render(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={initialJob} canAnalyze={true} canView={true} />
      </ToastProvider>
    );

    expect(await screen.findByText(/EXACT_COLOUR_LIMIT_EXCEEDED/)).toBeInTheDocument();

    const quantRadio = screen.getByRole("radio", { name: /Palette reduction \/ quantization/i });
    fireEvent.click(quantRadio);
    expect(quantRadio).toBeChecked();

    fireEvent.change(screen.getByLabelText("Palette name (optional)"), {
      target: { value: "873 Screen Palette" },
    });

    // Simulate asset replacement / parent rerender when an older exact palette exists on the job:
    // user-selected Quantized mode MUST NOT revert to Exact.
    const replacedJob: JobDetail = {
      ...initialJob,
      source_asset_id: "asset-873-b",
      source_asset: makeAsset({ id: "asset-873-b" }),
    };
    rerender(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={replacedJob} canAnalyze={true} canView={true} />
      </ToastProvider>
    );

    await waitFor(() => {
      expect(quantRadio).toBeChecked();
    });

    // Auto ink detection is the default for quantized analysis.
    const primaryQuantBtn = screen.getByRole("button", {
      name: "Re-run Colour Analysis (Quantized · Auto)",
    });
    fireEvent.click(primaryQuantBtn);

    await waitFor(() => {
      expect(postedBodies).toHaveLength(1);
    });
    expect(postedBodies[0]).toMatchObject({
      mode: "quantized",
      auto_colour_count: true,
      target_colour_count: null,
      source_asset_id: "asset-873-b",
      ignore_transparent: true,
      palette_name: "873 Screen Palette",
    });

    expect(await screen.findByText("873 Screen Palette")).toBeInTheDocument();
    expect(screen.queryByText(/EXACT_COLOUR_LIMIT_EXCEEDED/)).not.toBeInTheDocument();
  });

  it("defaults high-colour 216,688-colour artwork cleanly to Quantized while respecting manual toggle", async () => {
    const highColourAsset = makeAsset({
      id: "asset-216k",
      original_filename: "hetNEW.jpg",
      mime_type: "image/jpeg",
      width: 3141,
      height: 3800,
      has_alpha: false,
      detected_unique_colours: 216688,
    });
    const job216k: JobDetail = {
      ...makeJob(true),
      source_asset_id: "asset-216k",
      source_asset: highColourAsset,
    };

    const succeededRun: ProcessingRunItem = {
      id: "run-216k-quant",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: null,
      source_asset_id: "asset-216k",
      task_type: "analyze_palette",
      status: "succeeded",
      algorithm_name: "deterministic_cielab_kmeans",
      algorithm_version: "1.2.0",
      settings_json: {
        mode: "quantized",
        target_colour_count: 12,
        source_asset_id: "asset-216k",
        ignore_transparent: true,
      },
      progress_percent: 100,
      progress_stage: "completed",
      retry_count: 0,
      error_code: null,
      error_message: null,
      created_by_id: "u-1",
      started_at: "2026-11-28T13:15:00Z",
      completed_at: "2026-11-28T13:15:01Z",
      created_at: "2026-11-28T13:15:00Z",
      updated_at: "2026-11-28T13:15:01Z",
    };

    const palette216k = makePalette({
      id: "pal-216k",
      processing_run_id: "run-216k-quant",
      source_asset_id: "asset-216k",
      name: "Quantized Palette (12 colours)",
      analysis_mode: "quantized",
      target_colour_count: 12,
      unique_colour_count: 216688,
    });

    const postedBodies: Array<Record<string, unknown>> = [];
    let completed = false;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (method === "GET" && url.endsWith("/analysis")) {
        return new Response(
          JSON.stringify(
            makeState({
              source_asset: highColourAsset,
              detected_unique_colours: 216688,
              exceeds_exact_limit: true,
              latest_run: completed ? succeededRun : null,
              latest_palette: completed ? palette216k : null,
              palettes: completed ? [palette216k] : [],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }

      if (method === "POST" && url.endsWith("/jobs/job-1/analysis")) {
        postedBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
        completed = true;
        return new Response(JSON.stringify(succeededRun), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }

      return new Response(JSON.stringify({}), { status: 404 });
    });

    const { rerender } = render(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={job216k} canAnalyze={true} canView={true} />
      </ToastProvider>
    );

    expect(await screen.findByText(/2,?16,?688 distinct colours/)).toBeInTheDocument();
    const quantRadio = screen.getByRole("radio", { name: /Palette reduction \/ quantization/i });
    const exactRadio = screen.getByRole("radio", { name: /Exact colour extraction/i });

    expect(quantRadio).toBeChecked();
    expect(
      screen.getByRole("button", { name: "Run Colour Analysis (Quantized · Auto)" })
    ).toBeInTheDocument();

    // User can explicitly click Exact and parent rerender preserves their choice; clicking
    // Quantized then submits the accurate quantized payload cleanly.
    fireEvent.click(exactRadio);
    expect(exactRadio).toBeChecked();
    rerender(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={job216k} canAnalyze={true} canView={true} />
      </ToastProvider>
    );
    expect(exactRadio).toBeChecked();

    fireEvent.click(quantRadio);
    fireEvent.click(screen.getByRole("button", { name: "Run Colour Analysis (Quantized · Auto)" }));

    await waitFor(() => {
      expect(postedBodies).toHaveLength(1);
    });
    expect(postedBodies[0]).toMatchObject({
      mode: "quantized",
      auto_colour_count: true,
      target_colour_count: null,
      source_asset_id: "asset-216k",
      ignore_transparent: true,
    });
    expect(await screen.findByText("Quantized Palette (12 colours)")).toBeInTheDocument();
    expect(screen.queryByText(/EXACT_COLOUR_LIMIT_EXCEEDED/)).not.toBeInTheDocument();
  });

  it("supports interactive plate highlight overlay, composite cleanup toggle, and pixel eyedropper", async () => {
    const createUrlSpy = vi.fn(() => "blob:mock-preview-url");
    const revokeUrlSpy = vi.fn();
    Object.defineProperty(URL, "createObjectURL", {
      value: createUrlSpy,
      configurable: true,
      writable: true,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      value: revokeUrlSpy,
      configurable: true,
      writable: true,
    });

    const basePalette = makePalette();
    const namedPalette = makePalette({
      id: "pal-visual",
      name: "Visual Print Palette",
      entries: [
        {
          ...basePalette.entries[0]!,
          display_name: "Deep Indigo",
          hue_family: "Blue / Navy",
        },
        {
          ...basePalette.entries[1]!,
          display_name: "Antique Gold",
          hue_family: "Yellow / Gold",
        },
      ],
    });

    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.endsWith("/analysis")) {
        return new Response(
          JSON.stringify(
            makeState({
              latest_palette: namedPalette,
              palettes: [namedPalette],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/assets/asset-1/preview") || url.includes("/composite-preview")) {
        return new Response(new Blob(["png"], { type: "image/png" }), {
          status: 200,
          headers: { "Content-Type": "image/png" },
        });
      }
      if (url.includes("/plate-preview")) {
        return new Response(new Blob(["png"], { type: "image/png" }), {
          status: 200,
          headers: {
            "Content-Type": "image/png",
            "X-Plate-Matched-Percent": "49.50",
          },
        });
      }
      if (url.includes("/sample-pixel")) {
        return new Response(
          JSON.stringify({
            pixel_x: 20,
            pixel_y: 10,
            image_width: 40,
            image_height: 20,
            hex_value: "#18366F",
            rgb_r: 24,
            rgb_g: 54,
            rgb_b: 111,
            alpha: 255,
            suggested_name: "Deep Indigo",
            hue_family: "Blue / Navy",
            lab_l: 23.05,
            lab_a: 6.08,
            lab_b: -36.98,
            nearest_swatch_id: "entry-1",
            nearest_swatch_key: "c-001",
            nearest_swatch_name: "Deep Indigo",
            nearest_swatch_hex: "#18366F",
            nearest_delta_e: 0.0,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    render(
      <ToastProvider>
        <PalettePanel
          organizationId="org-1"
          job={makeJob(true)}
          canAnalyze={false}
          canView={true}
        />
      </ToastProvider>
    );

    expect(await screen.findByText("Visual Print Palette")).toBeInTheDocument();
    expect(screen.getAllByText("Blue / Navy").length).toBeGreaterThanOrEqual(1);

    // Inspect Plate toggle isolates swatch and loads plate-preview overlay
    const inspectBtns = screen.getAllByRole("button", { name: "Inspect Plate" });
    fireEvent.click(inspectBtns[0]!);
    expect(await screen.findByText("49.50% preview match")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide Plate" })).toBeInTheDocument();

    // Adjusting speckle cleanup triggers updated composite/plate requests
    fireEvent.change(screen.getByLabelText("Speckle cleanup:"), { target: { value: "48" } });
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes("cleanup_px=48"))).toBe(true);
    });

    // Clicking source image triggers exact pixel eyedropper lookup & renders match details
    const canvasTrigger = screen.getByRole("button", {
      name: "Inspect exact pixel colour on source artwork",
    });
    vi.spyOn(canvasTrigger, "getBoundingClientRect").mockReturnValue({
      left: 0,
      top: 0,
      width: 200,
      height: 100,
      right: 200,
      bottom: 100,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });
    fireEvent.click(canvasTrigger, { clientX: 50, clientY: 25 });

    expect(await screen.findByText("px (20, 10)")).toBeInTheDocument();
    expect(screen.getByText(/Nearest plate:/)).toBeInTheDocument();
    expect(screen.getByText(/ΔE00 0\.0/)).toBeInTheDocument();
  });

  it("supports spot_graphic auto-K payload, deduplicates banners, and switches separation views & loupe", async () => {
    const createUrlSpy = vi.fn(() => "blob:mock-sep-url");
    const revokeUrlSpy = vi.fn();
    Object.defineProperty(URL, "createObjectURL", {
      value: createUrlSpy,
      configurable: true,
      writable: true,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      value: revokeUrlSpy,
      configurable: true,
      writable: true,
    });

    const failedExactRun: ProcessingRunItem = {
      id: "run-4930-fail",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: null,
      source_asset_id: "asset-4930",
      task_type: "analyze_palette",
      status: "failed",
      algorithm_name: "deterministic_exact_histogram",
      algorithm_version: "1.0.0",
      settings_json: { mode: "exact" },
      progress_percent: 45,
      progress_stage: "failed",
      retry_count: 0,
      error_code: "EXACT_COLOUR_LIMIT_EXCEEDED",
      error_message:
        "Artwork contains 4,930 unique colours, exceeding the Exact extraction limit of 256.",
      created_by_id: "u-1",
      started_at: "2026-11-29T12:00:00Z",
      completed_at: "2026-11-29T12:00:01Z",
      created_at: "2026-11-29T12:00:00Z",
      updated_at: "2026-11-29T12:00:01Z",
    };

    const autoSpotRun: ProcessingRunItem = {
      ...failedExactRun,
      id: "run-4930-spot",
      status: "succeeded",
      algorithm_name: "deterministic_cielab_kmeans",
      algorithm_version: "1.4.0",
      settings_json: {
        mode: "quantized",
        strategy: "spot_graphic",
        auto_colour_count: true,
        target_colour_count: 4,
      },
      progress_percent: 100,
      progress_stage: "completed",
      error_code: null,
      error_message: null,
    };

    const spotPalette = makePalette({
      id: "pal-spot-4",
      source_asset_id: "asset-4930",
      processing_run_id: "run-4930-spot",
      name: "Quantized Palette (4 colours)",
      analysis_mode: "quantized",
      target_colour_count: 4,
      unique_colour_count: 4930,
      entries: [
        {
          ...makePalette().entries[0]!,
          id: "entry-s1",
          display_name: "Deep Indigo",
          hue_family: "Blue / Navy",
          cmyk: [78, 51, 0, 56],
          reference_code: "TCX 19-3921",
          reference_name: "Deep Indigo Navy",
          reference_delta_e: 0.0,
        },
        {
          ...makePalette().entries[1]!,
          id: "entry-s2",
          display_name: "Antique Gold",
          hue_family: "Yellow / Gold",
          cmyk: [0, 16, 52, 28],
          reference_code: "PMS 7557 C",
          reference_name: "Antique Gold",
          reference_delta_e: 0.0,
        },
      ],
    });

    const postedBodies: Array<Record<string, unknown>> = [];
    let completed = false;
    const requestedUrls: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      requestedUrls.push(url);

      if (method === "GET" && url.endsWith("/analysis")) {
        return new Response(
          JSON.stringify(
            makeState({
              source_asset: makeAsset({
                id: "asset-4930",
                detected_unique_colours: 4930,
              }),
              detected_unique_colours: 4930,
              exceeds_exact_limit: true,
              latest_run: completed ? autoSpotRun : failedExactRun,
              latest_palette: completed ? spotPalette : null,
              palettes: completed ? [spotPalette] : [],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (method === "POST" && url.endsWith("/jobs/job-1/analysis")) {
        postedBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
        completed = true;
        return new Response(JSON.stringify(autoSpotRun), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/plates?")) {
        return new Response(
          JSON.stringify({
            image_width: 115,
            image_height: 272,
            preview_width: 115,
            preview_height: 272,
            analyzed_pixels: 31280,
            underbase_pixel_count: 14000,
            underbase_coverage_percent: 44.76,
            plates: [
              {
                plate_index: 1,
                swatch_id: "entry-s1",
                entry_key: "c-001",
                display_name: "Deep Indigo",
                hex_value: "#18366F",
                rgb_r: 24,
                rgb_g: 54,
                rgb_b: 111,
                cmyk: [78, 51, 0, 56],
                hue_family: "Blue / Navy",
                reference_code: "TCX 19-3921",
                reference_name: "Deep Indigo Navy",
                reference_delta_e: 0.0,
                is_selected: true,
                pixel_count: 15640,
                coverage_percent: 50.0,
                island_count: 3,
                speckle_count: 1,
                bounding_box: [0, 0, 115, 272],
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (
        url.includes("/preview") ||
        url.includes("/composite-preview") ||
        url.includes("/plate-preview")
      ) {
        return new Response(new Blob(["png"], { type: "image/png" }), {
          status: 200,
          headers: { "Content-Type": "image/png", "X-Plate-Matched-Percent": "44.76" },
        });
      }
      if (url.includes("/sample-pixel")) {
        return new Response(
          JSON.stringify({
            pixel_x: 10,
            pixel_y: 20,
            image_width: 115,
            image_height: 272,
            hex_value: "#18366F",
            rgb_r: 24,
            rgb_g: 54,
            rgb_b: 111,
            cmyk: [78, 51, 0, 56],
            alpha: 255,
            suggested_name: "Deep Indigo",
            hue_family: "Blue / Navy",
            lab_l: 23.6,
            lab_a: 11.0,
            lab_b: -36.3,
            reference_code: "TCX 19-3921",
            reference_name: "Deep Indigo Navy",
            reference_delta_e: 0.0,
            loupe_grid: [
              ["#18366F", "#18366F", "#18366F", "#18366F", "#18366F"],
              ["#18366F", "#18366F", "#18366F", "#18366F", "#18366F"],
              ["#18366F", "#18366F", "#18366F", "#18366F", "#18366F"],
              ["#18366F", "#18366F", "#18366F", "#18366F", "#18366F"],
              ["#18366F", "#18366F", "#18366F", "#18366F", "#18366F"],
            ],
            nearest_swatch_id: "entry-s1",
            nearest_swatch_key: "c-001",
            nearest_swatch_name: "Deep Indigo",
            nearest_swatch_hex: "#18366F",
            nearest_delta_e: 0.0,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    const job4930: JobDetail = {
      ...makeJob(true),
      source_asset_id: "asset-4930",
      source_asset: makeAsset({ id: "asset-4930", detected_unique_colours: 4930 }),
    };
    render(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={job4930} canAnalyze={true} canView={true} />
      </ToastProvider>
    );

    // Red EXACT_COLOUR_LIMIT_EXCEEDED box renders cleanly WITHOUT redundant blue banner
    expect(await screen.findByText(/EXACT_COLOUR_LIMIT_EXCEEDED/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Select Quantized Mode" })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Extraction strategy"), {
      target: { value: "spot_graphic" },
    });
    // Auto ink detection is on by default.
    expect(screen.getByRole("checkbox", { name: /Auto-detect optimal ink count/i })).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Run Colour Analysis (Quantized · Auto)" }));

    await waitFor(() => {
      expect(postedBodies).toHaveLength(1);
    });
    expect(postedBodies[0]).toMatchObject({
      mode: "quantized",
      strategy: "spot_graphic",
      auto_colour_count: true,
      target_colour_count: null,
    });

    expect(await screen.findByText("Quantized Palette (4 colours)")).toBeInTheDocument();
    expect(screen.getAllByText(/cmyk\(78, 51, 0, 56%\)/).length).toBeGreaterThanOrEqual(1);

    // Open All Plates Grid & B&W Film Positive tabs
    fireEvent.click(screen.getByRole("tab", { name: /All Plates Grid/i }));
    expect(await screen.findByText(/3 islands/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Film Positive \(B&W\)/i }));
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes("view_mode=film_positive"))).toBe(true);
    });

    // Click artwork to confirm 5x5 loupe renders cleanly
    const loupeTrigger = screen.getByRole("tab", { name: "Original" });
    fireEvent.click(loupeTrigger);
    const canvasBtn = screen.getByRole("button", {
      name: "Inspect exact pixel colour on source artwork",
    });
    vi.spyOn(canvasBtn, "getBoundingClientRect").mockReturnValue({
      left: 0,
      top: 0,
      width: 100,
      height: 100,
      right: 100,
      bottom: 100,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });
    fireEvent.click(canvasBtn, { clientX: 10, clientY: 20 });
    expect(await screen.findByLabelText("5 by 5 magnified pixel loupe")).toBeInTheDocument();
    expect(screen.getByText(/TCX 19-3921 · Deep Indigo Navy/)).toBeInTheDocument();
  });

  it("supports backdrop isolation, Error Heatmap (ΔE), Halftone LPI, zoom/pan, and 1-click Pin & Lock colour recovery", async () => {
    const postedAnalysisBodies: Array<Record<string, unknown>> = [];
    const postedPinBodies: Array<Record<string, unknown>> = [];
    const requestedUrls: string[] = [];

    const baseAsset = makeAsset({ id: "asset-hm", detected_unique_colours: 4930 });
    const entry1 = {
      id: "entry-1",
      organization_id: "org-1",
      palette_id: "pal-hm-1",
      entry_key: "c-001",
      display_name: "Slate Ground",
      hex_value: "#363638",
      rgb_r: 54,
      rgb_g: 54,
      rgb_b: 56,
      pixel_count: 98400,
      coverage_percent: 82,
      origin_mode: "quantized" as const,
      is_selected: true,
      is_locked: false,
      sort_order: 0,
      created_at: "2026-11-29T07:00:00Z",
      updated_at: "2026-11-29T07:00:00Z",
    };
    const entry2 = {
      ...entry1,
      id: "entry-2",
      entry_key: "c-002",
      display_name: "Deep Indigo",
      hex_value: "#18366F",
      rgb_r: 24,
      rgb_g: 54,
      rgb_b: 111,
      pixel_count: 21600,
      coverage_percent: 18,
      sort_order: 1,
    };
    const paletteV1: PaletteDetail = makePalette({
      id: "pal-hm-1",
      source_asset_id: "asset-hm",
      analysis_mode: "quantized",
      target_colour_count: 2,
      name: "Recovered Tee",
      settings_json: {
        mode: "quantized",
        strategy: "photographic",
        ignore_border_background: true,
      },
      entries: [entry1, entry2],
    });
    const paletteAfterPin: PaletteDetail = {
      ...paletteV1,
      target_colour_count: 3,
      entries: [
        ...paletteV1.entries,
        {
          ...entry1,
          id: "entry-pinned",
          entry_key: "c-003",
          display_name: "Crimson Cherry",
          hex_value: "#9E1B32",
          rgb_r: 158,
          rgb_g: 27,
          rgb_b: 50,
          pixel_count: 5400,
          is_locked: true,
          coverage_percent: 4.5,
          sort_order: 2,
        },
      ],
    };

    let currentPalette = paletteV1;
    let currentRun: ProcessingRunItem = {
      id: "run-init",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: null,
      source_asset_id: "asset-hm",
      task_type: "analyze_palette",
      status: "succeeded",
      algorithm_name: "deterministic_cielab_kmeans",
      algorithm_version: "1.4.0",
      settings_json: { mode: "quantized", ignore_border_background: true },
      progress_percent: 100,
      progress_stage: "completed",
      retry_count: 0,
      error_code: null,
      error_message: null,
      created_by_id: "u-1",
      started_at: "2026-11-29T07:00:00Z",
      completed_at: "2026-11-29T07:00:01Z",
      created_at: "2026-11-29T07:00:00Z",
      updated_at: "2026-11-29T07:00:01Z",
    };

    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      requestedUrls.push(url);

      if (url.endsWith("/analysis") && method === "GET") {
        return new Response(
          JSON.stringify(
            makeState({
              source_asset: baseAsset,
              detected_unique_colours: 4930,
              exceeds_exact_limit: true,
              latest_run: currentRun,
              recent_runs: [currentRun],
              latest_palette: currentPalette,
              palettes: [currentPalette],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/analysis") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        postedAnalysisBodies.push(body);
        currentRun = { ...currentRun, id: "run-nobg" };
        return new Response(JSON.stringify(currentRun), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/plates")) {
        return new Response(
          JSON.stringify({
            image_width: 400,
            image_height: 400,
            preview_width: 400,
            preview_height: 400,
            analyzed_pixels: 120000,
            underbase_pixel_count: 50000,
            underbase_coverage_percent: 41.67,
            mean_delta_e: 6.45,
            p95_delta_e: 18.9,
            coverage_within_tolerance_percent: 91.2,
            worst_hotspot_x_norm: 0.75,
            worst_hotspot_y_norm: 0.25,
            worst_hotspot_hex: "#9E1B32",
            worst_hotspot_delta_e: 24.5,
            plates: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/sample-pixel")) {
        return new Response(
          JSON.stringify({
            pixel_x: 300,
            pixel_y: 100,
            image_width: 400,
            image_height: 400,
            hex_value: "#9E1B32",
            rgb_r: 158,
            rgb_g: 27,
            rgb_b: 50,
            cmyk: [0, 83, 68, 38],
            alpha: 255,
            suggested_name: "Crimson Cherry",
            hue_family: "Red",
            lab_l: 34.5,
            lab_a: 53.2,
            lab_b: 22.1,
            loupe_grid: [],
            nearest_swatch_id: "entry-1",
            nearest_swatch_key: "c-001",
            nearest_swatch_name: "Slate Ground",
            nearest_swatch_hex: "#363638",
            nearest_delta_e: 41.2,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith(`/palettes/${currentPalette.id}/entries`) && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        postedPinBodies.push(body);
        currentPalette = paletteAfterPin;
        return new Response(JSON.stringify(paletteAfterPin), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("preview") || url.includes("plate-preview")) {
        return new Response(new Blob(["png"], { type: "image/png" }), {
          status: 200,
          headers: {
            "Content-Type": "image/png",
            "X-Plate-Matched-Percent": "91.20",
          },
        });
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    const jobHm: JobDetail = {
      ...makeJob(true),
      source_asset_id: "asset-hm",
      source_asset: baseAsset,
    };
    render(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={jobHm} canAnalyze={true} canView={true} />
      </ToastProvider>
    );

    // Restores ignoreBorderBackground flag cleanly and re-runs with ignore_border_background=true
    const backdropToggle = await screen.findByRole("checkbox", {
      name: /Isolate subject \/ ignore studio backdrop/i,
    });
    expect(backdropToggle).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: /Re-run Colour Analysis/i }));
    await waitFor(() => {
      expect(postedAnalysisBodies).toHaveLength(1);
    });
    expect(postedAnalysisBodies[0]).toMatchObject({
      mode: "quantized",
      ignore_border_background: true,
    });

    // Error Heatmap tab streams view_mode=error_heatmap and shows Mean ΔE00 + Hotspot recovery
    fireEvent.click(screen.getByRole("tab", { name: /Error Heatmap \(ΔE\)/i }));
    expect(await screen.findByText(/6\.45/)).toBeInTheDocument();
    expect(screen.getByText(/91\.2%/)).toBeInTheDocument();
    expect(screen.getByText("#9E1B32")).toBeInTheDocument();
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes("view_mode=error_heatmap"))).toBe(true);
    });

    // Zoom 200% & Overlay opacity range control exist on Error Heatmap
    fireEvent.click(screen.getByRole("button", { name: "200%" }));
    const opacitySlider = screen.getByRole("slider", { name: /Plate overlay opacity/i });
    fireEvent.change(opacitySlider, { target: { value: "70" } });
    expect(opacitySlider).toHaveAttribute("aria-valuetext", "70%");

    // Inspect Hotspot -> 1-click "Pin & Lock Colour as Plate" adds Crimson Cherry cleanly
    fireEvent.click(screen.getByRole("button", { name: "Inspect Hotspot" }));
    const pinButton = await screen.findByRole("button", {
      name: /Pin & Lock Colour as Plate/i,
    });
    fireEvent.click(pinButton);
    await waitFor(() => {
      expect(postedPinBodies).toHaveLength(1);
    });
    expect(postedPinBodies[0]).toMatchObject({
      hex_value: "#9E1B32",
      display_name: "Crimson Cherry",
      is_locked: true,
    });
    expect(
      await screen.findByText(/Pinned Crimson Cherry \(#9E1B32\) as a locked plate\./)
    ).toBeInTheDocument();
    expect(await screen.findAllByText("Crimson Cherry")).toHaveLength(2);

    // Film Positive Halftone LPI toggle & selector
    fireEvent.click(screen.getByRole("tab", { name: /Film Positive \(B&W\)/i }));
    fireEvent.click(screen.getByLabelText(/Halftone Screen \(LPI\)/i));
    fireEvent.change(screen.getByLabelText("Halftone screen LPI"), {
      target: { value: "65" },
    });
    await waitFor(() => {
      expect(
        requestedUrls.some((u) => u.includes("halftone=true") && u.includes("halftone_lpi=65"))
      ).toBe(true);
    });
  });

  it("resets studio-backdrop isolation and palette name when source artwork is replaced, and offers 1-click plate increase on tight palettes", async () => {
    const asset1 = makeAsset({ id: "asset-first", detected_unique_colours: 4930 });
    const asset2 = makeAsset({
      id: "asset-second",
      original_filename: "black_bg_logo.png",
      checksum_sha256: "b".repeat(64),
      detected_unique_colours: 9200,
    });
    const pal1 = makePalette({
      id: "pal-first",
      source_asset_id: "asset-first",
      analysis_mode: "quantized",
      target_colour_count: 6,
      settings_json: { mode: "quantized", ignore_border_background: true },
      quality_status: "warning",
      p95_delta_e: 17.2,
      coverage_within_tolerance_percent: 71.5,
      recommended_target_colours: 10,
      quality_warnings: [
        "6 plates leave noticeable colour loss (95th pct ΔE00 17.2, within-tolerance 71.5%). Try 10 plates for higher colour fidelity.",
      ],
    });
    const run1: ProcessingRunItem = {
      id: "run-first",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: null,
      source_asset_id: "asset-first",
      task_type: "colour_analysis",
      status: "succeeded",
      algorithm_name: "deterministic_ciede2000_quantized",
      algorithm_version: "1.5.0",
      settings_json: {},
      progress_percent: 100,
      progress_stage: "completed",
      retry_count: 0,
      error_code: null,
      error_message: null,
      created_by_id: "u-1",
      started_at: "2026-11-28T12:00:00Z",
      completed_at: "2026-11-28T12:00:01Z",
      created_at: "2026-11-28T12:00:00Z",
      updated_at: "2026-11-28T12:00:01Z",
    };

    let activeAsset = asset1;
    let activePaletteResp: PaletteDetail | null = pal1;
    const postedBodies: Record<string, unknown>[] = [];

    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (url.endsWith("/analysis") && method === "GET") {
        return new Response(
          JSON.stringify(
            makeState({
              source_asset: activeAsset,
              detected_unique_colours: activeAsset.detected_unique_colours ?? 5000,
              exceeds_exact_limit: true,
              latest_run: activePaletteResp ? run1 : null,
              recent_runs: activePaletteResp ? [run1] : [],
              latest_palette: activePaletteResp,
              palettes: activePaletteResp ? [activePaletteResp] : [],
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/analysis") && method === "POST") {
        postedBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
        return new Response(JSON.stringify(run1), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/plates")) {
        return new Response(
          JSON.stringify({
            image_width: 400,
            image_height: 400,
            preview_width: 400,
            preview_height: 400,
            analyzed_pixels: 120000,
            underbase_pixel_count: 50000,
            underbase_coverage_percent: 41.67,
            mean_delta_e: 4.1,
            p95_delta_e: 17.2,
            coverage_within_tolerance_percent: 71.5,
            plates: [],
            validation: {
              is_valid: true,
              quality_status: "warning",
              active_plate_count: 6,
              expected_plate_count: 6,
              opaque_source_pixels: 120000,
              covered_opaque_pixels: 120000,
              missing_opaque_pixels: 0,
              unexpected_transparent_holes: 0,
              unexpected_composite_colors: 0,
              invalid_alpha_pixels: 0,
              plate_composite_desync_pixels: 0,
              total_speckle_count: 0,
              excessive_speckles: false,
              fractured_plate_count: 0,
              mean_delta_e: 4.1,
              p95_delta_e: 17.2,
              max_delta_e: 22.0,
              coverage_within_tolerance_percent: 71.5,
              recommended_target_colours: 10,
              issues: [
                {
                  code: "TIGHT_PALETTE_COLOUR_LOSS",
                  severity: "warning",
                  message: "6 plates lose subtle highlights.",
                  recommendation: "Increase to 10 plates.",
                },
              ],
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("preview")) {
        return new Response(new Blob(["png"], { type: "image/png" }), {
          status: 200,
          headers: { "Content-Type": "image/png" },
        });
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    const jobFirst: JobDetail = {
      ...makeJob(true),
      source_asset_id: asset1.id,
      source_asset: asset1,
    };
    const { rerender } = render(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={jobFirst} canAnalyze={true} canView={true} />
      </ToastProvider>
    );

    // Wait for asset1 state: tight palette alert & validation badge appear, backdrop checked
    expect(await screen.findByText(/Try 10 plates for higher colour fidelity/i)).toBeInTheDocument();
    expect(await screen.findByText("Tight Palette")).toBeInTheDocument();
    const backdropBox = screen.getByRole("checkbox", {
      name: /Isolate subject \/ ignore studio backdrop/i,
    });
    expect(backdropBox).toBeChecked();

    // Enter a custom palette name on asset1, then click 1-click "Increase to 10 plates"
    const nameInput = screen.getByPlaceholderText(/Base Screen Palette/i);
    fireEvent.change(nameInput, { target: { value: "tiger" } });
    fireEvent.click(screen.getByRole("button", { name: /Increase to 10 plates/i }));
    await waitFor(() => {
      expect(postedBodies).toHaveLength(1);
    });
    expect(postedBodies[0]).toMatchObject({
      mode: "quantized",
      target_colour_count: 10,
      source_asset_id: "asset-first",
    });

    // Replace source artwork in parent job -> asset2 has no palette yet
    activeAsset = asset2;
    activePaletteResp = null;
    const jobReplaced: JobDetail = {
      ...makeJob(true),
      source_asset_id: asset2.id,
      source_asset: asset2,
    };
    rerender(
      <ToastProvider>
        <PalettePanel organizationId="org-1" job={jobReplaced} canAnalyze={true} canView={true} />
      </ToastProvider>
    );

    // Studio-backdrop toggle & stale custom name MUST reset cleanly on replaced artwork
    await waitFor(() => {
      expect(
        screen.getByRole("checkbox", { name: /Isolate subject \/ ignore studio backdrop/i })
      ).not.toBeChecked();
      expect(screen.getByPlaceholderText(/Base Screen Palette/i)).toHaveValue("");
    });
  });
});
