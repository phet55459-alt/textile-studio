import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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
import { AuthProvider } from "@/features/auth/auth-context";
import { DesignWorkspace } from "@/features/studio/design-workspace";
import { InkList } from "@/features/studio/ink-list";
import { ScreenEditor, projectUndoRedo } from "@/features/studio/screen-editor";
import {
  DEFAULT_SEPARATION_OPTIONS,
  ResolutionControls,
  chooseProcessingScale,
  describeInputReport,
  describeOptions,
  optionsFromSettings,
} from "@/features/studio/separation-settings";
import type {
  EditHistoryState,
  PaletteDetail,
  PermissionCode,
  SeparationPlateItem,
  SeparationSetDetail,
} from "@/types/api";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/jobs/job-1",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

/* ------------------------------------------------------------------ fixtures ------ */

const PERMISSIONS: PermissionCode[] = [
  "org:dashboard:view",
  "project:view",
  "artwork:view",
  "artwork:upload",
  "analysis:run",
  "separation:generate",
  "preflight:run",
  "export:create",
  "export:download",
  "plate:edit",
];

function makeMe() {
  return {
    user: {
      id: "u-1",
      email: "designer@textile.test",
      full_name: "Asha Mehta",
      auth_provider: "local",
      is_active: true,
      created_at: "2026-11-28T09:00:00Z",
      updated_at: "2026-11-28T09:00:00Z",
    },
    active_organization_id: "org-1",
    active_organization: {
      membership_id: "m-1",
      organization_id: "org-1",
      organization_name: "Surat Textile Studio",
      organization_slug: "surat-textile",
      organization_status: "active",
      role_key: "owner_admin",
      role_name: "Owner / Admin",
      status: "active",
      permissions: PERMISSIONS,
    },
    memberships: [],
    allow_self_registration: true,
  };
}

const SOURCE_ASSET = {
  id: "asset-1",
  organization_id: "org-1",
  job_id: "job-1",
  asset_type: "source_artwork",
  original_filename: "paisley_border_classic.jpg",
  mime_type: "image/jpeg",
  file_size_bytes: 412_000,
  width: 900,
  height: 700,
  pixel_count: 630_000,
  colour_mode: "RGB",
  has_alpha: false,
  embedded_dpi_x: 300,
  embedded_dpi_y: 300,
  checksum_sha256: "abc",
  is_immutable: true,
  preview_asset_id: null,
  // Keeps the canvas from fetching image blobs: these tests are about the controls.
  preview_status: "failed",
  preview_error: null,
  is_active: true,
  created_by_id: "u-1",
  created_at: "2026-12-01T09:46:00Z",
  updated_at: "2026-12-01T09:46:00Z",
};

function makeJob() {
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: "My designs",
    project_status: "active",
    name: "Paisley border classic",
    customer_reference: null,
    workflow_type: "colour_layers",
    status: "draft",
    notes: null,
    source_asset_id: "asset-1",
    current_revision_id: "rev-1",
    created_by_id: "u-1",
    assigned_to_id: null,
    created_by: { id: "u-1", full_name: "Asha Mehta", email: "designer@textile.test" },
    assigned_to: null,
    asset_count: 1,
    allowed_next_statuses: [],
    created_at: "2026-12-01T09:45:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    source_asset: SOURCE_ASSET,
    assets: [SOURCE_ASSET],
    preserved_source_assets: [],
  };
}

function makeEntry(
  id: string,
  name: string,
  hex: string,
  sort: number,
  extra: Record<string, unknown> = {}
) {
  return {
    id,
    organization_id: "org-1",
    palette_id: "pal-1",
    entry_key: id,
    display_name: name,
    hex_value: hex,
    rgb_r: 0,
    rgb_g: 0,
    rgb_b: 0,
    pixel_count: 1000,
    coverage_percent: 10,
    origin_mode: "quantized",
    is_selected: true,
    is_locked: false,
    sort_order: sort,
    created_at: "2026-12-01T09:47:00Z",
    updated_at: "2026-12-01T09:47:00Z",
    ...extra,
  };
}

function makePalette(
  entries = [
    makeEntry("e-cream", "Antique White", "#ECE2CC", 0),
    makeEntry("e-maroon", "Wine Maroon", "#80182A", 1),
    makeEntry("e-indigo", "Deep Indigo", "#183C70", 2),
  ]
) {
  return {
    id: "pal-1",
    organization_id: "org-1",
    job_id: "job-1",
    revision_id: "rev-1",
    processing_run_id: "run-a",
    source_asset_id: "asset-1",
    name: "Auto palette",
    analysis_mode: "quantized",
    algorithm_name: "ink_discovery",
    algorithm_version: "1",
    settings_json: {},
    source_checksum_sha256: "abc",
    target_colour_count: null,
    ignore_transparent: true,
    total_pixels: 630_000,
    analyzed_pixels: 630_000,
    transparent_pixels: 0,
    unique_colour_count: 3,
    is_confirmed: false,
    confirmed_at: null,
    confirmed_by_id: null,
    quality_status: "passed",
    mean_delta_e: 0.5,
    entries,
    created_at: "2026-12-01T09:47:00Z",
    updated_at: "2026-12-01T09:47:00Z",
  };
}

function analysisState(palette: unknown) {
  return {
    job_id: "job-1",
    source_asset: SOURCE_ASSET,
    detected_unique_colours: 4000,
    exceeds_exact_limit: true,
    latest_run: null,
    recent_runs: [{ id: "run-a", status: "succeeded" }],
    latest_palette: palette,
    palettes: [palette],
    config: {},
  };
}

function makePlate(
  id: string,
  setId: string,
  name: string,
  hex: string,
  sort: number,
  meta = {}
): SeparationPlateItem {
  return {
    id,
    organization_id: "org-1",
    separation_set_id: setId,
    palette_entry_id: `pe-${sort}`,
    mask_asset_id: `mask-${id}`,
    name,
    colour_hex: hex,
    rgb_r: 0,
    rgb_g: 0,
    rgb_b: 0,
    canvas_width: 100,
    canvas_height: 80,
    origin_x: 0,
    origin_y: 0,
    is_visible: true,
    sort_order: sort,
    swatch_metadata_json: { coverage_percent: 50, ...meta },
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
  };
}

function makeSet(
  id: string,
  plateIds: [string, string],
  overrides: Partial<SeparationSetDetail> = {}
): SeparationSetDetail {
  return {
    id,
    organization_id: "org-1",
    job_id: "job-1",
    revision_id: `rev-${id}`,
    revision_number: 1,
    revision_status: "draft",
    palette_id: "pal-1",
    processing_run_id: "run-s",
    composite_preview_asset_id: `comp-${id}`,
    canvas_width: 100,
    canvas_height: 80,
    origin_x: 0,
    origin_y: 0,
    mask_representation: "binary",
    algorithm_name: "rotary_spot_core",
    algorithm_version: "2",
    settings_json: {},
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
      makePlate(plateIds[0], id, "Deep Navy", "#18366F", 0),
      makePlate(plateIds[1], id, "Antique Gold", "#B89A58", 1),
    ],
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    ...overrides,
  };
}

function history(
  set: SeparationSetDetail,
  extra: Partial<EditHistoryState> = {}
): EditHistoryState {
  return {
    separation_set: set,
    operations: [],
    can_undo: Boolean(set.can_undo),
    can_redo: Boolean(set.can_redo),
    has_unsaved_edits: Boolean(set.has_unsaved_edits),
    unsaved_edit_count: set.unsaved_edit_count ?? 0,
    active_sequence_number: 0,
    is_working_draft: Boolean(set.is_working_draft),
    is_baseline: Boolean(set.is_baseline),
    baseline_revision_id: null,
    ...extra,
  };
}

/* ------------------------------------------------------------------ fetch harness -- */

type Handler = (url: string, init: RequestInit | undefined) => Response | Promise<Response>;

interface Call {
  method: string;
  url: string;
  body: unknown;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mockApi(routes: Record<string, Handler>): Call[] {
  const calls: Call[] = [];
  const table = Object.entries(routes).map(([key, handler]) => {
    const [method, pattern] = key.split(" ", 2) as [string, string];
    return { method, re: new RegExp(pattern), handler };
  });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input.toString();
    const method = (init?.method ?? "GET").toUpperCase();
    let body: unknown = null;
    if (typeof init?.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    calls.push({ method, url, body });
    const path = url.replace(/^https?:\/\/[^/]+/, "");
    if (method === "GET" && path === "/api/v1/me") {
      return json(makeMe());
    }
    const hit = table.find((r) => r.method === method && r.re.test(path));
    return hit
      ? hit.handler(url, init)
      : json({ error: { code: "NOT_FOUND", message: "nope" } }, 404);
  });
  return calls;
}

function path(c: Call): string {
  return c.url.replace(/^https?:\/\/[^/]+\/api\/v1\/organizations\/org-1/, "").replace(/\?.*$/, "");
}

const BASE = "/api/v1/organizations/org-1";

function workspaceRoutes(getPalette: () => unknown, extra: Record<string, Handler> = {}) {
  return {
    [`GET ${BASE}/jobs/job-1$`]: () => json(makeJob()),
    [`GET ${BASE}/jobs/job-1/analysis$`]: () => json(analysisState(getPalette())),
    [`GET ${BASE}/jobs/job-1/separations$`]: () =>
      json({ job_id: "job-1", latest_run: null, recent_runs: [], active_separation_set: null }),
    ...extra,
  } satisfies Record<string, Handler>;
}

function renderWorkspace() {
  return render(
    <ToastProvider>
      <AuthProvider>
        <DesignWorkspace jobId="job-1" />
      </AuthProvider>
    </ToastProvider>
  );
}

/** Every element measures as an 800 x 600 box at the origin (jsdom has no layout). */
function mockLayout() {
  return vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
    left: 0,
    top: 0,
    width: 800,
    height: 600,
    right: 800,
    bottom: 600,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  } as DOMRect);
}

/** Pan and zoom the editor applied to the design frame. */
function frameTransform(canvas: HTMLElement) {
  const frame = canvas.firstElementChild as HTMLElement;
  const m = /translate\(([-\d.]+)px, ([-\d.]+)px\) scale\(([-\d.]+)\)/.exec(frame.style.transform);
  if (!m) {
    throw new Error(`no transform: ${frame.style.transform}`);
  }
  return { panX: Number(m[1]), panY: Number(m[2]), zoom: Number(m[3]) };
}

/* ------------------------------------------------------------------ tests --------- */

describe("Studio tools: separation controls, eyedropper inks and the screen retouch editor", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(() => null);
    const proto = Element.prototype as unknown as Record<string, unknown>;
    proto.setPointerCapture ??= () => {};
    proto.releasePointerCapture ??= () => {};
    proto.hasPointerCapture ??= () => false;
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("summarises options and reads back what a finished run used", () => {
    expect(describeOptions(DEFAULT_SEPARATION_OPTIONS)).toBe("Automatic, tuned to this file");
    expect(
      describeOptions({ ...DEFAULT_SEPARATION_OPTIONS, min_speckle_px: 16, jpeg_repair: "on" })
    ).toBe("Detail: Extra clean · JPEG repair: On");
    expect(optionsFromSettings(null)).toBeNull();
    // Runs from before these controls existed read as the automatic defaults.
    expect(optionsFromSettings({ matching_rule: "nearest_cielab" })).toEqual(
      DEFAULT_SEPARATION_OPTIONS
    );
    expect(
      optionsFromSettings({
        denoise: "strong",
        smoothing: 2,
        detail_recovery: false,
        min_speckle_px: 8,
        jpeg_repair: "bogus",
      })
    ).toEqual({
      denoise: "strong",
      jpeg_repair: "auto",
      smoothing: 2,
      detail_recovery: false,
      min_speckle_px: 8,
      processing_scale: "auto",
    });
    expect(
      describeInputReport({
        denoise_applied: "light",
        jpeg_repair_applied: true,
        detail_recovery: true,
      })
    ).toBe("Light noise cleanup · JPEG colour repair · fine-line recovery");
  });

  it("screen resolution: web-size art is rebuilt at print resolution, mirroring the server", () => {
    // Same cases as apps/api/tests/test_working_resolution.py (choose_processing_scale).
    expect(chooseProcessingScale(736, 1104)).toBe(3);
    expect(chooseProcessingScale(900, 700)).toBe(3);
    expect(chooseProcessingScale(1500, 1200)).toBe(2);
    expect(chooseProcessingScale(640, 480)).toBe(4);
    expect(chooseProcessingScale(2600, 2000)).toBe(1);
    expect(chooseProcessingScale(900, 700, "auto", 300)).toBe(1);
    expect(chooseProcessingScale(1000, 800, "auto", 150)).toBe(2);
    expect(chooseProcessingScale(1500, 1200, 4)).toBe(2); // 12 MP cap
    expect(chooseProcessingScale(736, 1104, 1)).toBe(1);
    expect(chooseProcessingScale(0, 0)).toBe(1);

    expect(describeOptions({ ...DEFAULT_SEPARATION_OPTIONS, processing_scale: 1 })).toBe(
      "Original resolution"
    );
    expect(describeOptions({ ...DEFAULT_SEPARATION_OPTIONS, processing_scale: 4 })).toBe(
      "Resolution: 4×"
    );
    expect(optionsFromSettings({ processing_scale: 2 })?.processing_scale).toBe(2);
    expect(optionsFromSettings({ processing_scale: 9 })?.processing_scale).toBe("auto");
    expect(
      describeInputReport({
        denoise_applied: "off",
        processing_scale: 3,
        source_width: 736,
        source_height: 1104,
      })
    ).toBe(
      `No noise cleanup needed · screens rebuilt at 3× (${(2208).toLocaleString()} × ${(3312).toLocaleString()} px)`
    );

    const onChange = vi.fn();
    const { rerender } = render(
      <ResolutionControls
        options={DEFAULT_SEPARATION_OPTIONS}
        onChange={onChange}
        artwork={{ width: 736, height: 1104, dpi: 72 }}
      />
    );
    const group = screen.getByRole("radiogroup", { name: "Screen resolution" });
    expect(within(group).getByRole("radio", { name: "Auto 3×" })).toHaveAttribute(
      "aria-checked",
      "true"
    );
    expect(
      screen.getByText(`${(2208).toLocaleString()} × ${(3312).toLocaleString()} px`)
    ).toBeInTheDocument();
    fireEvent.click(within(group).getByRole("radio", { name: "Original" }));
    expect(onChange).toHaveBeenCalledWith({ processing_scale: 1 });

    rerender(
      <ResolutionControls
        options={{ ...DEFAULT_SEPARATION_OPTIONS, processing_scale: 4 }}
        onChange={onChange}
        artwork={{ width: 1500, height: 1200 }}
      />
    );
    expect(
      screen.getByText(`${(3000).toLocaleString()} × ${(2400).toLocaleString()} px`)
    ).toBeInTheDocument();
    expect(screen.getByText(/Limited to 12 megapixels/)).toBeInTheDocument();
  });

  it("artwork step shows print readiness and lets the user choose image enhancement", async () => {
    mockApi(workspaceRoutes(() => makePalette()));
    renderWorkspace();
    expect(await screen.findByRole("heading", { name: "3 inks" })).toBeInTheDocument();
    const [steps] = screen.getAllByRole("list", { name: "Steps" });
    fireEvent.click(within(steps as HTMLElement).getByRole("button", { name: "Artwork" }));

    expect(await screen.findByText("Print readiness")).toBeInTheDocument();
    expect(
      screen.getByText("Enough resolution for clean engraving at full size.")
    ).toBeInTheDocument();
    expect(screen.getByText("JPEG compression")).toBeInTheDocument();
    const repair = screen.getByRole("radiogroup", { name: "JPEG colour repair" });
    fireEvent.click(within(repair).getByRole("radio", { name: "On" }));
    expect(within(repair).getByRole("radio", { name: "On" })).toHaveAttribute(
      "aria-checked",
      "true"
    );
    expect(JSON.parse(window.localStorage.getItem("ts.sepopts.job-1") ?? "{}")).toMatchObject({
      jpeg_repair: "on",
    });
  });

  it("colours step: separation settings travel with the run", async () => {
    let palette = makePalette();
    const calls = mockApi(
      workspaceRoutes(() => palette, {
        [`PATCH ${BASE}/palettes/pal-1$`]: () => {
          palette = { ...palette, is_confirmed: true };
          return json(palette);
        },
        [`POST ${BASE}/jobs/job-1/separations$`]: () =>
          json({ id: "run-s", status: "queued" }, 202),
      })
    );
    renderWorkspace();
    expect(await screen.findByRole("heading", { name: "3 inks" })).toBeInTheDocument();
    expect(screen.getByText("Automatic, tuned to this file")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Separation settings/ }));
    const detail = screen.getByRole("radiogroup", { name: "Smallest detail kept" });
    fireEvent.click(within(detail).getByRole("radio", { name: "Fine" }));
    const noise = screen.getByRole("radiogroup", { name: "Noise cleanup" });
    fireEvent.click(within(noise).getByRole("radio", { name: "Light" }));
    fireEvent.change(screen.getByRole("slider", { name: "Edge smoothing" }), {
      target: { value: "0.5" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: /Fine-line recovery/ }));
    expect(
      screen.getByText(
        "Detail: Fine · Edges: Crisp · Noise cleanup: Light · Fine-line recovery off"
      )
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Looks good — separate screens/ }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && path(c) === "/jobs/job-1/separations")).toBe(
        true
      )
    );
    const run = calls.find((c) => c.method === "POST" && path(c) === "/jobs/job-1/separations");
    expect(run?.body).toEqual({
      denoise: "light",
      jpeg_repair: "auto",
      smoothing: 0.5,
      detail_recovery: false,
      min_speckle_px: 2,
      processing_scale: "auto",
    });

    fireEvent.click(screen.getByRole("button", { name: "Reset to automatic" }));
    expect(screen.getByText("Automatic, tuned to this file")).toBeInTheDocument();
  });

  it("colours step: the eyedropper adds the exact artwork colour as a locked ink; Esc cancels", async () => {
    let palette = makePalette();
    const calls = mockApi(
      workspaceRoutes(() => palette, {
        [`GET ${BASE}/jobs/job-1/assets/asset-1/sample-pixel`]: () =>
          json({
            pixel_x: 450,
            pixel_y: 350,
            image_width: 900,
            image_height: 700,
            hex_value: "#c8a24b",
            rgb_r: 200,
            rgb_g: 162,
            rgb_b: 75,
            alpha: 255,
            suggested_name: "Antique Gold",
            hue_family: "yellow",
            lab_l: 70,
            lab_a: 5,
            lab_b: 45,
            nearest_swatch_id: null,
            nearest_swatch_key: null,
            nearest_swatch_name: null,
            nearest_swatch_hex: null,
          }),
        [`POST ${BASE}/jobs/job-1/palettes/pal-1/entries$`]: () => {
          palette = {
            ...palette,
            entries: [
              ...palette.entries,
              makeEntry("e-gold", "Antique Gold", "#C8A24B", 3, { is_locked: true }),
            ],
          };
          return json(palette, 201);
        },
      })
    );
    renderWorkspace();
    expect(await screen.findByRole("heading", { name: "3 inks" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add an ink from the artwork" }));
    expect(screen.getByText("Click a colour to add it as an ink")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByText("Click a colour to add it as an ink")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add an ink from the artwork" }));
    const frame = screen.getByTestId("design-stage-frame");
    vi.spyOn(frame, "getBoundingClientRect").mockReturnValue({
      left: 100,
      top: 50,
      width: 900,
      height: 700,
      right: 1000,
      bottom: 750,
      x: 100,
      y: 50,
      toJSON: () => ({}),
    } as DOMRect);
    fireEvent.click(frame, { clientX: 550, clientY: 400 });

    expect(await screen.findByRole("heading", { name: "4 inks" })).toBeInTheDocument();
    const sample = calls.find((c) => c.url.includes("/sample-pixel"));
    expect(sample?.url).toContain("x_norm=0.500000");
    expect(sample?.url).toContain("y_norm=0.500000");
    expect(sample?.url).toContain("palette_id=pal-1");
    expect(calls.find((c) => c.method === "POST" && path(c).endsWith("/entries"))?.body).toEqual({
      hex_value: "#C8A24B",
      rgb_r: 200,
      rgb_g: 162,
      rgb_b: 75,
      display_name: "Antique Gold",
      is_locked: true,
    });
    expect(screen.queryByText("Click a colour to add it as an ink")).not.toBeInTheDocument();
  });

  it("ink editor: a locked ink changes colour via unlock → set → lock, and inks merge", async () => {
    let palette = makePalette([
      makeEntry("e-cream", "Antique White", "#ECE2CC", 0, { is_locked: true }),
      makeEntry("e-maroon", "Wine Maroon", "#80182A", 1),
    ]) as unknown as PaletteDetail;
    const calls = mockApi({
      [`PATCH ${BASE}/palettes/pal-1/entries/e-cream$`]: (_url, init) => {
        const body = JSON.parse(String(init?.body)) as { hex_value?: string; is_locked?: boolean };
        palette = {
          ...palette,
          entries: palette.entries.map((e) =>
            e.id === "e-cream"
              ? {
                  ...e,
                  hex_value: body.hex_value ?? e.hex_value,
                  is_locked: body.is_locked ?? e.is_locked,
                }
              : e
          ),
        };
        return json(palette);
      },
      [`POST ${BASE}/palettes/pal-1/merge$`]: () =>
        json({ ...palette, entries: palette.entries.filter((e) => e.id !== "e-cream") }),
    });
    const onChange = vi.fn();
    render(
      <ToastProvider>
        <InkList
          organizationId="org-1"
          palette={palette}
          canEdit
          busy={false}
          pickTarget={null}
          onRequestPick={() => {}}
          onPaletteChange={onChange}
        />
      </ToastProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Edit Antique White" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Hex colour" }), {
      target: { value: "#f1e6cf" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Use this colour" }));
    await waitFor(() => expect(onChange).toHaveBeenCalledTimes(1));
    expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
      { hex_value: "#F1E6CF", is_locked: false },
      { is_locked: true },
    ]);

    fireEvent.change(screen.getByRole("combobox", { name: "Merge into another ink" }), {
      target: { value: "e-maroon" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Merge" }));
    await waitFor(() => expect(onChange).toHaveBeenCalledTimes(2));
    // The ink is locked, so the deliberate merge unlocks it first.
    expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
      { hex_value: "#F1E6CF", is_locked: false },
      { is_locked: true },
      { is_locked: false },
    ]);
    expect(calls.find((c) => path(c) === "/palettes/pal-1/merge")?.body).toEqual({
      entry_ids: ["e-cream", "e-maroon"],
      target_entry_id: "e-maroon",
      confirm: true,
    });
  });

  it("screen editor: exclusive brush strokes queue in order, follow the draft fork, and undo", async () => {
    const base = makeSet("set-1", ["p-navy", "p-gold"]);
    const draft1 = makeSet("set-d", ["d-navy", "d-gold"], {
      is_working_draft: true,
      is_baseline: false,
      has_unsaved_edits: true,
      unsaved_edit_count: 1,
      can_undo: true,
      composite_preview_asset_id: "comp-d1",
    });
    const draft2 = { ...draft1, unsaved_edit_count: 2, composite_preview_asset_id: "comp-d2" };
    let applies = 0;
    const calls = mockApi({
      [`GET ${BASE}/jobs/job-1/separation-sets/set-1/edits$`]: () => json(history(base)),
      [`POST ${BASE}/jobs/job-1/separation-sets/set-1/edits$`]: () => {
        applies += 1;
        return json(history(draft1));
      },
      [`POST ${BASE}/jobs/job-1/separation-sets/set-d/edits$`]: () => {
        applies += 1;
        return json(history(draft2));
      },
      [`POST ${BASE}/jobs/job-1/separation-sets/set-d/edits/undo$`]: () =>
        json(history({ ...draft1, can_redo: true })),
    });
    const onSetChanged = vi.fn();
    mockLayout();
    render(
      <ToastProvider>
        <ScreenEditor
          organizationId="org-1"
          jobId="job-1"
          sourceAssetId="asset-1"
          separationSet={base}
          canEdit
          onSetChanged={onSetChanged}
          onSaved={() => {}}
          onDraftDiscarded={() => {}}
          onClose={() => {}}
        />
      </ToastProvider>
    );

    const canvas = screen.getByRole("application", { name: "Screen editor canvas" });
    // The design is fitted and centred in the measured canvas.
    const { panX, panY, zoom } = frameTransform(canvas);
    expect(Math.abs(panX + (100 * zoom) / 2 - 400)).toBeLessThanOrEqual(1);
    expect(Math.abs(panY + (80 * zoom) / 2 - 300)).toBeLessThanOrEqual(1);
    const at = (x: number, y: number) => ({ clientX: panX + x * zoom, clientY: panY + y * zoom });

    // Keyboard: E picks the eraser, B goes back to the brush.
    fireEvent.keyDown(window, { key: "e" });
    expect(screen.getByRole("button", { name: "Eraser (E)" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    fireEvent.keyDown(window, { key: "b" });
    expect(screen.getByRole("button", { name: "Paint (B)" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );

    // Stroke 1 on the first screen, running past the right edge of the artwork.
    fireEvent.pointerDown(canvas, { ...at(10, 20), button: 0, pointerId: 1 });
    fireEvent.pointerMove(canvas, { ...at(60, 20), pointerId: 1 });
    fireEvent.pointerMove(canvas, { ...at(104, 20), pointerId: 1 });
    fireEvent.pointerUp(canvas, { ...at(104, 20), pointerId: 1 });
    // Stroke 2 on the second screen, drawn before the first one has come back.
    fireEvent.click(screen.getByRole("button", { name: /^(?!Lock|Unlock).*Antique Gold/ }));
    fireEvent.pointerDown(canvas, { ...at(30, 50), button: 0, pointerId: 1 });
    fireEvent.pointerUp(canvas, { ...at(30, 50), pointerId: 1 });

    await waitFor(() => expect(applies).toBe(2));
    const edits = calls.filter((c) => c.method === "POST" && path(c).endsWith("/edits"));
    expect(edits.map(path)).toEqual([
      "/jobs/job-1/separation-sets/set-1/edits",
      // The first edit forked a working draft: the second goes to it, by screen position.
      "/jobs/job-1/separation-sets/set-d/edits",
    ]);
    expect(edits[0]?.body).toMatchObject({
      plate_id: "p-navy",
      operation_type: "brush",
      parameters: { size: 12, exclusive: true },
    });
    const pts = (edits[0]?.body as { parameters: { points: [number, number][] } }).parameters
      .points;
    expect(pts[0]).toEqual([10, 20]);
    // Off-canvas points are clamped to the last column so the server accepts the stroke.
    expect(pts[pts.length - 1]).toEqual([99, 20]);
    expect(edits[1]?.body).toMatchObject({
      plate_id: "d-gold",
      operation_type: "brush",
      parameters: { points: [[30, 50]], exclusive: true },
    });
    expect(onSetChanged).toHaveBeenLastCalledWith(draft2);
    expect(await screen.findByText("2 unsaved edits")).toBeInTheDocument();

    await act(async () => {
      fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    });
    await waitFor(() =>
      expect(calls.some((c) => path(c) === "/jobs/job-1/separation-sets/set-d/edits/undo")).toBe(
        true
      )
    );
  });

  it("screen editor: a draft with every edit undone has nothing to save and closes quietly", async () => {
    // The server keeps the draft open after the last undo (has_unsaved_edits, 0 edits).
    const empty = makeSet("set-d", ["p-navy", "p-gold"], {
      is_working_draft: true,
      is_baseline: false,
      has_unsaved_edits: true,
      unsaved_edit_count: 0,
      can_redo: true,
    });
    const calls = mockApi({
      [`GET ${BASE}/jobs/job-1/separation-sets/set-d/edits$`]: () => json(history(empty)),
      [`POST ${BASE}/jobs/job-1/separation-sets/set-d/discard-draft$`]: () =>
        json({ separation_set: null }),
    });
    mockLayout();
    const onClose = vi.fn();
    render(
      <ToastProvider>
        <ScreenEditor
          organizationId="org-1"
          jobId="job-1"
          sourceAssetId={null}
          separationSet={empty}
          canEdit
          onSetChanged={() => {}}
          onSaved={() => {}}
          onDraftDiscarded={() => {}}
          onClose={onClose}
        />
      </ToastProvider>
    );
    expect(await screen.findByRole("button", { name: "No changes to save" })).toBeDisabled();
    expect(screen.getByText("No changes")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(screen.queryByText("You have unsaved edits. Save them as a new revision?")).toBeNull();
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/discard-draft"))).toBe(true);
    expect(calls.some((c) => c.method === "POST" && c.url.includes("/revisions"))).toBe(false);
  });

  it("screen editor: a quick Ctrl+Z, Ctrl+Z steps back twice even while the first undo runs", async () => {
    const op = (n: number, undone: boolean) => ({
      id: `op-${n}`,
      sequence_number: n,
      operation_type: "brush",
      is_undone: undone,
      parameters_json: {},
    });
    const ops = (undone: number) =>
      [op(1, undone >= 2), op(2, undone >= 1)] as unknown as EditHistoryState["operations"];
    const draft = makeSet("set-u", ["p-navy", "p-gold"], {
      is_working_draft: true,
      is_baseline: false,
      has_unsaved_edits: true,
      unsaved_edit_count: 2,
      can_undo: true,
    });
    let releaseFirst: () => void = () => {};
    const firstUndoGate = new Promise<void>((r) => {
      releaseFirst = r;
    });
    let undos = 0;
    const calls = mockApi({
      [`GET ${BASE}/jobs/job-1/separation-sets/set-u/edits$`]: () =>
        json(history(draft, { operations: ops(0) })),
      [`POST ${BASE}/jobs/job-1/separation-sets/set-u/edits/undo$`]: async () => {
        undos += 1;
        if (undos === 1) {
          await firstUndoGate;
          return json(
            history(
              { ...draft, unsaved_edit_count: 1, can_redo: true },
              { operations: ops(1), can_undo: true, can_redo: true, unsaved_edit_count: 1 }
            )
          );
        }
        return json(
          history(
            { ...draft, unsaved_edit_count: 0, can_undo: false, can_redo: true },
            { operations: ops(2), can_undo: false, can_redo: true, unsaved_edit_count: 0 }
          )
        );
      },
    });
    mockLayout();
    render(
      <ToastProvider>
        <ScreenEditor
          organizationId="org-1"
          jobId="job-1"
          sourceAssetId={null}
          separationSet={draft}
          canEdit
          onSetChanged={() => {}}
          onSaved={() => {}}
          onDraftDiscarded={() => {}}
          onClose={() => {}}
        />
      </ToastProvider>
    );
    await screen.findByText("2 unsaved edits");
    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    await waitFor(() => expect(undos).toBe(1));
    // The first undo is still on its way to the server: the second press must still count.
    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    // A third press has nothing left to undo once the two queued undos have run.
    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    releaseFirst();
    await screen.findByText("No changes");
    expect(calls.filter((c) => c.method === "POST" && c.url.endsWith("/edits/undo"))).toHaveLength(
      2
    );
  });

  it("projects undo and redo through queued edits", () => {
    const ops = [
      { sequence_number: 1, is_undone: false },
      { sequence_number: 2, is_undone: true },
    ];
    expect(projectUndoRedo({ canUndo: true, canRedo: true, operations: ops }, [])).toEqual({
      canUndo: true,
      canRedo: true,
    });
    // one undoable edit: after a queued undo nothing is left to undo, two things to redo
    expect(projectUndoRedo({ canUndo: true, canRedo: true, operations: ops }, ["undo"])).toEqual({
      canUndo: false,
      canRedo: true,
    });
    // a new edit clears the redo stack
    expect(
      projectUndoRedo({ canUndo: false, canRedo: true, operations: ops }, ["undo", "edit"])
    ).toEqual({ canUndo: true, canRedo: false });
    expect(projectUndoRedo({ canUndo: false, canRedo: false }, [])).toEqual({
      canUndo: false,
      canRedo: false,
    });
  });

  it("screen editor: paint over one screen, straight lines, a straight-edged lasso and line weight", async () => {
    const three = (id: string, ids: [string, string, string], extra = {}) => {
      const set = makeSet(id, [ids[0], ids[1]], extra);
      set.plates = [...set.plates, makePlate(ids[2], id, "Rust", "#A0402A", 2)];
      set.plate_count = 3;
      return set;
    };
    const base = three("set-1", ["p-navy", "p-gold", "p-rust"]);
    base.plates[2] = {
      ...base.plates[2]!,
      swatch_metadata_json: { coverage_percent: 5, locked: true },
    };
    const draft = three("set-d", ["d-navy", "d-gold", "d-rust"], {
      is_working_draft: true,
      is_baseline: false,
      has_unsaved_edits: true,
      unsaved_edit_count: 1,
      can_undo: true,
    });
    draft.plates[2] = { ...draft.plates[2]!, swatch_metadata_json: { coverage_percent: 5 } };
    let applies = 0;
    const calls = mockApi({
      [`GET ${BASE}/jobs/job-1/separation-sets/set-1/edits$`]: () => json(history(base)),
      [`POST ${BASE}/jobs/job-1/separation-sets/set-(1|d)/edits$`]: () => {
        applies += 1;
        return json(history(draft));
      },
    });
    mockLayout();
    render(
      <ToastProvider>
        <ScreenEditor
          organizationId="org-1"
          jobId="job-1"
          sourceAssetId={null}
          separationSet={base}
          canEdit
          maxMorphPx={4}
          onSetChanged={() => {}}
          onSaved={() => {}}
          onDraftDiscarded={() => {}}
          onClose={() => {}}
        />
      </ToastProvider>
    );
    const canvas = screen.getByRole("application", { name: "Screen editor canvas" });
    const { panX, panY, zoom } = frameTransform(canvas);
    const at = (x: number, y: number) => ({ clientX: panX + x * zoom, clientY: panY + y * zoom });
    const edits = () => calls.filter((c) => c.method === "POST" && path(c).endsWith("/edits"));

    // "Paint over" lists the other screens (never the active one); locked ones can't be chosen.
    const over = screen.getByRole("combobox", { name: "Paint over" });
    const labels = within(over)
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(labels).toEqual([
      "Any ink or bare fabric",
      "Only over 2. Antique Gold",
      "Only over 3. Rust (locked)",
      "Only over bare fabric",
    ]);
    expect(within(over).getByRole("option", { name: "Only over 3. Rust (locked)" })).toBeDisabled();
    fireEvent.change(over, { target: { value: "s:1" } });
    expect(screen.getByText(/Paints Deep Navy only where Antique Gold is now/)).toBeInTheDocument();

    // A dab, then Shift+click: a straight stroke from where the dab ended.
    fireEvent.pointerDown(canvas, { ...at(10, 20), button: 0, pointerId: 1 });
    fireEvent.pointerUp(canvas, { ...at(10, 20), pointerId: 1 });
    await waitFor(() => expect(applies).toBe(1));
    fireEvent.pointerDown(canvas, { ...at(40, 20), button: 0, pointerId: 1, shiftKey: true });
    fireEvent.pointerUp(canvas, { ...at(40, 20), pointerId: 1, shiftKey: true });
    await waitFor(() => expect(applies).toBe(2));
    expect(edits()[0]?.body).toMatchObject({
      plate_id: "p-navy",
      operation_type: "brush",
      parameters: { points: [[10, 20]], exclusive: true, only_over_plate_id: "p-gold" },
    });
    // After the draft fork the screen to paint over is found again by its position.
    expect(edits()[1]?.body).toMatchObject({
      plate_id: "d-navy",
      parameters: {
        points: [
          [10, 20],
          [40, 20],
        ],
        only_over_plate_id: "d-gold",
      },
    });

    // Straight-edged lasso limited to bare fabric: click corners, Enter closes it.
    fireEvent.keyDown(window, { key: "l" });
    fireEvent.click(screen.getByRole("radio", { name: "Straight lines" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Fill over" }), {
      target: { value: "ground" },
    });
    for (const [x, y] of [
      [10, 10],
      [50, 10],
    ] as const) {
      fireEvent.pointerDown(canvas, { ...at(x, y), button: 0, pointerId: 1 });
      fireEvent.pointerUp(canvas, { ...at(x, y), pointerId: 1 });
    }
    expect(screen.getByRole("button", { name: "Finish" })).toBeDisabled();
    // Esc throws a half-placed outline away without sending anything.
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("button", { name: "Finish" })).not.toBeInTheDocument();
    for (const [x, y] of [
      [10, 10],
      [50, 10],
      [50, 40],
      [30, 45],
    ] as const) {
      fireEvent.pointerDown(canvas, { ...at(x, y), button: 0, pointerId: 1 });
      fireEvent.pointerUp(canvas, { ...at(x, y), pointerId: 1 });
    }
    expect(screen.getByText(/^4 corners\./)).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Backspace" });
    expect(screen.getByText(/^3 corners\./)).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Enter" });
    await waitFor(() => expect(applies).toBe(3));
    expect(edits()[2]?.body).toMatchObject({
      plate_id: "d-navy",
      operation_type: "lasso",
      parameters: {
        points: [
          [10, 10],
          [50, 10],
          [50, 40],
        ],
        mode: "add",
        only_over_plate_id: "ground",
      },
    });

    // Line weight: thin Deep Navy by 2 px, only where it meets Rust.
    fireEvent.keyDown(window, { key: "w" });
    fireEvent.click(screen.getByRole("radio", { name: "Thin" }));
    const amount = screen.getByRole("slider", { name: "Line weight amount" });
    expect(amount).toHaveAttribute("max", "4");
    fireEvent.change(amount, { target: { value: "2" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Give pixels to" }), {
      target: { value: "s:2" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Thin Deep Navy by 2 px" }));
    await waitFor(() => expect(applies).toBe(4));
    expect(edits()[3]?.body).toEqual({
      plate_id: "d-navy",
      operation_type: "morphology",
      parameters: { exclusive: true, amount_px: -2, only_over_plate_id: "d-rust" },
    });
  });

  it("screen editor: locked screens refuse paint, and cleanup runs over every screen", async () => {
    const base = makeSet("set-1", ["p-navy", "p-gold"]);
    base.plates[0] = {
      ...base.plates[0]!,
      swatch_metadata_json: { coverage_percent: 50, locked: true },
    };
    const calls = mockApi({
      [`GET ${BASE}/jobs/job-1/separation-sets/set-1/edits$`]: () => json(history(base)),
      [`POST ${BASE}/jobs/job-1/separation-sets/set-1/edits$`]: () =>
        json(history({ ...base, has_unsaved_edits: true, unsaved_edit_count: 1 })),
    });
    mockLayout();
    render(
      <ToastProvider>
        <ScreenEditor
          organizationId="org-1"
          jobId="job-1"
          sourceAssetId={null}
          separationSet={base}
          canEdit
          onSetChanged={() => {}}
          onSaved={() => {}}
          onDraftDiscarded={() => {}}
          onClose={() => {}}
        />
      </ToastProvider>
    );
    const canvas = screen.getByRole("application", { name: "Screen editor canvas" });
    fireEvent.pointerDown(canvas, { clientX: 400, clientY: 300, button: 0, pointerId: 1 });
    fireEvent.pointerUp(canvas, { clientX: 400, clientY: 300, pointerId: 1 });
    expect(
      (await screen.findAllByText("Deep Navy is locked. Unlock it to paint.")).length
    ).toBeGreaterThan(0);
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    fireEvent.keyDown(window, { key: "k" });
    fireEvent.click(screen.getByRole("button", { name: "Clean up" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      plate_id: null,
      operation_type: "cleanup",
      parameters: { scope: "all", min_area_px: 8, fill_holes: true },
    });
  });

  it("screen editor: smooth edges by brush or whole screen, rectangle and ellipse selections", async () => {
    window.localStorage.setItem("ts.editor.brush", "10");
    const base = makeSet("set-1", ["p-navy", "p-gold"]);
    let applies = 0;
    const calls = mockApi({
      [`GET ${BASE}/jobs/job-1/separation-sets/set-1/edits$`]: () => json(history(base)),
      [`POST ${BASE}/jobs/job-1/separation-sets/set-1/edits$`]: () => {
        applies += 1;
        return json(history({ ...base, has_unsaved_edits: true, unsaved_edit_count: applies }));
      },
    });
    mockLayout();
    render(
      <ToastProvider>
        <ScreenEditor
          organizationId="org-1"
          jobId="job-1"
          sourceAssetId={null}
          separationSet={base}
          canEdit
          onSetChanged={() => {}}
          onSaved={() => {}}
          onDraftDiscarded={() => {}}
          onClose={() => {}}
        />
      </ToastProvider>
    );
    const canvas = screen.getByRole("application", { name: "Screen editor canvas" });
    const { panX, panY, zoom } = frameTransform(canvas);
    const at = (x: number, y: number) => ({ clientX: panX + x * zoom, clientY: panY + y * zoom });
    const edits = () => calls.filter((c) => c.method === "POST" && path(c).endsWith("/edits"));

    // S picks Smooth edges; a stroke smooths the active screen under the brush.
    fireEvent.keyDown(window, { key: "s" });
    expect(
      screen.getByText(/Brush over jagged or stair-stepped edges of Deep Navy/)
    ).toBeInTheDocument();
    fireEvent.pointerDown(canvas, { ...at(20, 30), button: 0, pointerId: 1 });
    fireEvent.pointerMove(canvas, { ...at(40, 30), pointerId: 1 });
    fireEvent.pointerUp(canvas, { ...at(40, 30), pointerId: 1 });
    await waitFor(() => expect(applies).toBe(1));
    expect(edits()[0]?.body).toEqual({
      plate_id: "p-navy",
      operation_type: "smooth",
      parameters: {
        scope: "plate",
        strength: 1.5,
        keep_fine_detail: true,
        points: [
          [20, 30],
          [40, 30],
        ],
        size: 10,
      },
    });

    // Strong, every screen, fine lines included, the whole design at once.
    fireEvent.click(screen.getByRole("radio", { name: "Strong" }));
    fireEvent.click(
      within(screen.getByRole("radiogroup", { name: "Smooth" })).getByRole("radio", {
        name: "All screens",
      })
    );
    fireEvent.click(screen.getByRole("checkbox", { name: "Keep fine lines and dots" }));
    fireEvent.click(screen.getByRole("button", { name: "Smooth all screens" }));
    await waitFor(() => expect(applies).toBe(2));
    expect(edits()[1]?.body).toEqual({
      plate_id: null,
      operation_type: "smooth",
      parameters: { scope: "all", strength: 2.5, keep_fine_detail: false },
    });

    // Rectangle selection: drag corner to corner; it becomes a four-corner lasso.
    fireEvent.keyDown(window, { key: "l" });
    fireEvent.click(screen.getByRole("radio", { name: "Rectangle" }));
    fireEvent.pointerDown(canvas, { ...at(10, 10), button: 0, pointerId: 1 });
    fireEvent.pointerMove(canvas, { ...at(30, 25), pointerId: 1 });
    fireEvent.pointerMove(canvas, { ...at(50, 40), pointerId: 1 });
    fireEvent.pointerUp(canvas, { ...at(50, 40), pointerId: 1 });
    await waitFor(() => expect(applies).toBe(3));
    expect(edits()[2]?.body).toMatchObject({
      plate_id: "p-navy",
      operation_type: "lasso",
      parameters: {
        points: [
          [10, 10],
          [50, 10],
          [50, 40],
          [10, 40],
        ],
        mode: "add",
      },
    });

    // Ellipse selection with Shift: a circle, sent as a many-sided outline inside the drag box.
    fireEvent.click(screen.getByRole("radio", { name: "Ellipse" }));
    fireEvent.pointerDown(canvas, { ...at(20, 20), button: 0, pointerId: 1 });
    fireEvent.pointerMove(canvas, { ...at(60, 40), pointerId: 1, shiftKey: true });
    fireEvent.pointerUp(canvas, { ...at(60, 40), pointerId: 1, shiftKey: true });
    await waitFor(() => expect(applies).toBe(4));
    const circle = (edits()[3]?.body as { parameters: { points: [number, number][] } }).parameters
      .points;
    expect(circle.length).toBeGreaterThanOrEqual(12);
    const xs = circle.map((p) => p[0]);
    const ys = circle.map((p) => p[1]);
    expect(Math.min(...xs)).toBe(20);
    expect(Math.max(...xs)).toBe(60);
    expect(Math.min(...ys)).toBe(20);
    expect(Math.max(...ys)).toBe(60);

    // A click without a drag selects nothing and sends nothing.
    fireEvent.pointerDown(canvas, { ...at(30, 30), button: 0, pointerId: 1 });
    fireEvent.pointerUp(canvas, { ...at(30, 30), pointerId: 1 });
    await new Promise((r) => setTimeout(r, 30));
    expect(applies).toBe(4);
    window.localStorage.removeItem("ts.editor.brush");
  });
});
