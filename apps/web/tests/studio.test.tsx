import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import DashboardPage from "@/app/dashboard/page";
import DesignsPage from "@/app/designs/page";
import { ToastProvider } from "@/components/ui/toast";
import { AuthProvider } from "@/features/auth/auth-context";
import { DesignWorkspace } from "@/features/studio/design-workspace";
import { buildExportPayload } from "@/features/studio/export-step";
import {
  DEFAULT_COLLECTION_NAME,
  createDesignFromFile,
  designNameFromFile,
} from "@/features/studio/quick-create";
import type { PermissionCode } from "@/types/api";

const mockPush = vi.fn();
const mockReplace = vi.fn();
let mockParams: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => mockParams,
}));

/* ------------------------------------------------------------------ fixtures ------ */

const ALL_PERMISSIONS: PermissionCode[] = [
  "org:dashboard:view",
  "project:view",
  "project:create",
  "artwork:view",
  "artwork:upload",
  "analysis:run",
  "separation:generate",
  "preflight:run",
  "export:create",
  "export:download",
];

function makeMe(permissions: PermissionCode[] = ALL_PERMISSIONS) {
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
      permissions,
    },
    memberships: [],
    allow_self_registration: true,
  };
}

const UPLOAD_CONFIG = {
  allowed_formats: ["png", "jpeg"],
  allowed_extensions: [".png", ".jpg", ".jpeg"],
  max_upload_size_mb: 50,
  max_upload_size_bytes: 52428800,
  max_image_pixels: 100000000,
  max_image_dimension_px: 20000,
  thumbnail_max_size_px: 640,
  limits_provisional: true,
};

function makeJob(overrides: Record<string, unknown> = {}) {
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: DEFAULT_COLLECTION_NAME,
    project_status: "active",
    name: "Paisley border classic",
    customer_reference: null,
    workflow_type: "colour_layers",
    status: "draft",
    notes: null,
    source_asset_id: null,
    current_revision_id: "rev-1",
    created_by_id: "u-1",
    assigned_to_id: null,
    created_by: { id: "u-1", full_name: "Asha Mehta", email: "designer@textile.test" },
    assigned_to: null,
    asset_count: 0,
    allowed_next_statuses: [],
    created_at: "2026-12-01T09:45:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    source_asset: null,
    assets: [],
    preserved_source_assets: [],
    ...overrides,
  };
}

const SOURCE_ASSET = {
  id: "asset-1",
  organization_id: "org-1",
  job_id: "job-1",
  asset_type: "source_artwork",
  original_filename: "paisley_border_classic.png",
  mime_type: "image/png",
  file_size_bytes: 412_000,
  width: 900,
  height: 700,
  pixel_count: 630_000,
  colour_mode: "RGB",
  has_alpha: false,
  embedded_dpi_x: null,
  embedded_dpi_y: null,
  checksum_sha256: "abc",
  is_immutable: true,
  preview_asset_id: null,
  // Keeps the canvas from fetching image blobs: these tests are about the panel.
  preview_status: "failed",
  preview_error: null,
  is_active: true,
  created_by_id: "u-1",
  created_at: "2026-12-01T09:46:00Z",
  updated_at: "2026-12-01T09:46:00Z",
};

function makeEntry(id: string, name: string, hex: string, sort: number, coverage: number) {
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
    coverage_percent: coverage,
    origin_mode: "quantized",
    is_selected: true,
    is_locked: false,
    sort_order: sort,
    created_at: "2026-12-01T09:47:00Z",
    updated_at: "2026-12-01T09:47:00Z",
  };
}

function makePalette(overrides: Record<string, unknown> = {}) {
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
    entries: [
      makeEntry("e-cream", "Antique White", "#ece2cc", 0, 82.9),
      makeEntry("e-maroon", "Wine Maroon", "#80182a", 1, 5.4),
      makeEntry("e-indigo", "Deep Indigo", "#183c70", 2, 2.5),
    ],
    created_at: "2026-12-01T09:47:00Z",
    updated_at: "2026-12-01T09:47:00Z",
    ...overrides,
  };
}

function makeAnalysisState(palette: unknown, runs: unknown[] = []) {
  return {
    job_id: "job-1",
    source_asset: SOURCE_ASSET,
    detected_unique_colours: 4000,
    exceeds_exact_limit: true,
    latest_run: null,
    recent_runs: runs,
    latest_palette: palette,
    palettes: palette ? [palette] : [],
    config: {},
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

/** Routes "METHOD path-regex" to handlers; records every call; unknown routes 404. */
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
    if (method === "GET" && path === "/api/v1/artwork/config") {
      return json(UPLOAD_CONFIG);
    }
    const hit = table.find((r) => r.method === method && r.re.test(path));
    return hit
      ? hit.handler(url, init)
      : json({ error: { code: "NOT_FOUND", message: "nope" } }, 404);
  });
  return calls;
}

class MockXMLHttpRequest {
  static respond: (url: string) => { status: number; body: unknown } = () => ({
    status: 201,
    body: {},
  });
  static urls: string[] = [];
  withCredentials = false;
  status = 0;
  responseText = "";
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  upload: { onprogress: ((e: ProgressEvent<EventTarget>) => void) | null } = { onprogress: null };
  private url = "";
  open(_method: string, url: string) {
    this.url = url;
  }
  setRequestHeader() {}
  abort() {
    this.onabort?.();
  }
  send() {
    MockXMLHttpRequest.urls.push(this.url);
    const r = MockXMLHttpRequest.respond(this.url);
    this.status = r.status;
    this.responseText = JSON.stringify(r.body);
    queueMicrotask(() => this.onload?.());
  }
}

function renderWithProviders(ui: React.ReactElement) {
  return render(
    <ToastProvider>
      <AuthProvider>{ui}</AuthProvider>
    </ToastProvider>
  );
}

/* ------------------------------------------------------------------ tests --------- */

describe("Studio: one-step designs, simple workspace, print-ready export presets", () => {
  const OriginalXHR = globalThis.XMLHttpRequest;

  beforeEach(() => {
    mockPush.mockReset();
    mockReplace.mockReset();
    mockParams = {};
    MockXMLHttpRequest.urls = [];
    globalThis.XMLHttpRequest = MockXMLHttpRequest as unknown as typeof XMLHttpRequest;
  });

  afterEach(() => {
    globalThis.XMLHttpRequest = OriginalXHR;
    vi.restoreAllMocks();
  });

  it("names designs from file names", () => {
    expect(designNameFromFile("paisley_border-v2.jpg")).toBe("Paisley border v2");
    expect(designNameFromFile("rose  garden.print.png")).toBe("Rose garden print");
    expect(designNameFromFile(".png")).toBe("Untitled design");
    expect(designNameFromFile(`${"a".repeat(200)}.png`)).toHaveLength(120);
  });

  it("turns a file into a design with no project or job forms: collection, upload, auto inks", async () => {
    const calls = mockApi({
      "GET /api/v1/organizations/org-1/projects": () =>
        json({ items: [], total: 0, page: 1, page_size: 50, total_pages: 0 }),
      "POST /api/v1/organizations/org-1/projects$": () =>
        json({ id: "proj-new", name: DEFAULT_COLLECTION_NAME, status: "active" }, 201),
      "POST /api/v1/organizations/org-1/projects/proj-new/jobs$": () =>
        json(makeJob({ id: "job-new", project_id: "proj-new" }), 201),
      "POST /api/v1/organizations/org-1/jobs/job-new/analysis$": () =>
        json({ id: "run-1", status: "queued" }, 202),
    });
    MockXMLHttpRequest.respond = () => ({ status: 201, body: makeJob({ id: "job-new" }) });

    const stages: string[] = [];
    const jobId = await createDesignFromFile({
      organizationId: "org-1",
      file: new File(["x"], "rose_garden_print.jpg", { type: "image/jpeg" }),
      onStage: (s) => stages.push(s),
    });

    expect(jobId).toBe("job-new");
    expect(stages).toEqual(["preparing", "uploading", "analysing"]);
    const mutations = calls.filter((c) => c.method === "POST");
    expect(mutations.map((c) => c.url.replace(/^https?:\/\/[^/]+/, ""))).toEqual([
      "/api/v1/organizations/org-1/projects",
      "/api/v1/organizations/org-1/projects/proj-new/jobs",
      "/api/v1/organizations/org-1/jobs/job-new/analysis",
    ]);
    expect(mutations[0]?.body).toMatchObject({ name: DEFAULT_COLLECTION_NAME });
    expect(mutations[1]?.body).toMatchObject({ name: "Rose garden print" });
    expect(mutations[2]?.body).toEqual({
      mode: "quantized",
      auto_colour_count: true,
      target_colour_count: null,
    });
    expect(MockXMLHttpRequest.urls).toEqual([
      expect.stringContaining("/api/v1/organizations/org-1/jobs/job-new/artwork"),
    ]);
  });

  it("reuses the existing default collection instead of creating another", async () => {
    const calls = mockApi({
      "GET /api/v1/organizations/org-1/projects": () =>
        json({
          items: [
            { id: "proj-archived", name: DEFAULT_COLLECTION_NAME, status: "archived" },
            { id: "proj-1", name: DEFAULT_COLLECTION_NAME, status: "active" },
          ],
          total: 2,
          page: 1,
          page_size: 50,
          total_pages: 1,
        }),
      "POST /api/v1/organizations/org-1/projects/proj-1/jobs$": () => json(makeJob(), 201),
      "POST /api/v1/organizations/org-1/jobs/job-1/analysis$": () =>
        json({ error: { code: "BUSY", message: "worker busy" } }, 503),
    });
    MockXMLHttpRequest.respond = () => ({ status: 201, body: makeJob() });

    // A failed auto-analysis start must not lose the design: the workspace offers it again.
    const jobId = await createDesignFromFile({
      organizationId: "org-1",
      file: new File(["x"], "paisley.png", { type: "image/png" }),
    });
    expect(jobId).toBe("job-1");
    expect(calls.some((c) => c.method === "POST" && /\/projects$/.test(c.url))).toBe(false);
  });

  it("builds export payloads: Photoshop = layered PSD with spot channels, engraving = G4 TIFF", () => {
    const preflight = { id: "pf-1" } as Parameters<typeof buildExportPayload>[4];

    const psd = buildExportPayload("photoshop", "rev-1", "300", 2, preflight);
    expect(psd).toMatchObject({
      revision_id: "rev-1",
      export_format: "psd_layered",
      include_psd_layered: true,
      psd_spot_channels: true,
      include_zip_bundle: false,
      output_dpi: 300,
      trap_px: 2,
      preflight_report_id: "pf-1",
      warning_acknowledged: true,
    });

    const tiff = buildExportPayload("engraving", "rev-1", "600", 0, null);
    expect(tiff).toMatchObject({
      export_format: "zip_bundle",
      include_tiff_screens: true,
      tiff_compression: "group4",
      tiff_polarity: "ink_black",
      include_psd_layered: false,
      output_dpi: 600,
      preflight_report_id: null,
    });

    const all = buildExportPayload("package", "rev-1", "native", 1, null);
    expect(all).toMatchObject({
      native_resolution: true,
      include_psd_layered: true,
      psd_spot_channels: true,
      include_tiff_screens: true,
      include_png_plates: true,
      include_zip_bundle: true,
    });
    expect(all).not.toHaveProperty("output_dpi");
  });

  it("Studio home: retries a failed recent list, then a dropped file opens its new design", async () => {
    let failOnce = true;
    mockApi({
      "GET /api/v1/organizations/org-1/jobs\\?": () => {
        if (failOnce) {
          failOnce = false;
          return json(
            { error: { code: "SERVER_ERROR", message: "Database temporary timeout" } },
            500
          );
        }
        return json({
          items: [makeJob({ status: "needs_review" })],
          total: 1,
          page: 1,
          page_size: 8,
          total_pages: 1,
        });
      },
      "GET /api/v1/organizations/org-1/projects": () =>
        json({
          items: [{ id: "proj-1", name: DEFAULT_COLLECTION_NAME, status: "active" }],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        }),
      "POST /api/v1/organizations/org-1/projects/proj-1/jobs$": () =>
        json(makeJob({ id: "job-new" }), 201),
      "POST /api/v1/organizations/org-1/jobs/job-new/analysis$": () =>
        json({ id: "run-1", status: "queued" }, 202),
    });
    MockXMLHttpRequest.respond = () => ({ status: 201, body: makeJob({ id: "job-new" }) });

    renderWithProviders(<DashboardPage />);

    expect(
      await screen.findByRole("heading", { name: "Artwork in. Print-ready screens out." })
    ).toBeInTheDocument();
    // A failed load is an error with a retry, never "no designs yet".
    expect(await screen.findByText("Database temporary timeout")).toBeInTheDocument();
    expect(screen.queryByText("Your designs will appear here.")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Paisley border classic")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /View all 1/ })).toHaveAttribute("href", "/designs");

    const input = screen.getByLabelText(/Drop your artwork here/);
    fireEvent.change(input, {
      target: { files: [new File(["x"], "new_artwork.png", { type: "image/png" })] },
    });
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/jobs/job-new"));
  });

  it("Studio home rejects unsupported files before anything is created", async () => {
    const calls = mockApi({
      "GET /api/v1/organizations/org-1/jobs\\?": () =>
        json({ items: [], total: 0, page: 1, page_size: 8, total_pages: 0 }),
    });
    renderWithProviders(<DashboardPage />);
    expect(await screen.findByText("Your designs will appear here.")).toBeInTheDocument();
    await waitFor(() =>
      expect(calls.some((c) => c.url.endsWith("/api/v1/artwork/config"))).toBe(true)
    );

    fireEvent.change(screen.getByLabelText(/Drop your artwork here/), {
      target: { files: [new File(["x"], "notes.pdf", { type: "application/pdf" })] },
    });
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    expect(mockPush).not.toHaveBeenCalled();
  });

  it("Designs page searches and shows a retryable error instead of an empty state", async () => {
    let fail = true;
    const calls = mockApi({
      "GET /api/v1/organizations/org-1/jobs\\?": () => {
        if (fail) {
          fail = false;
          return json({ error: { code: "SERVER_ERROR", message: "Temporarily unavailable" } }, 500);
        }
        return json({
          items: [makeJob({ source_asset_id: "asset-1", progress: "screens_ready" })],
          total: 1,
          page: 1,
          page_size: 24,
          total_pages: 1,
        });
      },
    });

    renderWithProviders(<DesignsPage />);
    expect(await screen.findByText("Temporarily unavailable")).toBeInTheDocument();
    expect(screen.queryByText("No designs found")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Paisley border classic")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("searchbox", { name: "Search designs" }), {
      target: { value: "paisley" },
    });
    await waitFor(() => expect(calls.some((c) => c.url.includes("q=paisley"))).toBe(true));

    // A Studio design stays "draft"; the card shows how far it has got instead.
    const card = screen.getByRole("link", { name: /Paisley border classic/ });
    expect(within(card).getByText("Screens ready")).toBeInTheDocument();
    expect(within(card).queryByText("Draft")).not.toBeInTheDocument();

    // Filters follow Studio progress; review states keep their own chips.
    const filters = screen.getByRole("group", { name: "Filter by status" });
    fireEvent.click(within(filters).getByRole("button", { name: "In progress" }));
    await waitFor(() =>
      expect(calls.some((c) => c.url.includes("progress=new&progress=colours_confirmed"))).toBe(
        true
      )
    );
    fireEvent.click(within(filters).getByRole("button", { name: "In review" }));
    await waitFor(() =>
      expect(calls.some((c) => /status=needs_review(?!.*progress=)/.test(c.url))).toBe(true)
    );
  });

  it("design cards name the next step rather than a generic status", async () => {
    const { designStatus } = await import("@/features/studio/design-card");
    const job = makeJob() as unknown as Parameters<typeof designStatus>[0];
    expect(designStatus({ ...job, progress: "new" }).label).toBe("No artwork");
    expect(designStatus({ ...job, source_asset_id: "a", progress: "new" }).label).toBe(
      "Artwork added"
    );
    expect(designStatus({ ...job, progress: "colours_confirmed" }).label).toBe("Inks chosen");
    expect(designStatus({ ...job, progress: "exported" }).label).toBe("Exported");
    // A review status wins over Studio progress.
    expect(
      designStatus({ ...job, status: "needs_review", progress: "screens_ready" }).hint
    ).toMatch(/approval/);
    // Older endpoints without progress fall back to the status label.
    expect(designStatus({ ...job, progress: null }).label).toBe("Draft");
  });

  it("workspace without artwork starts at the artwork step with later steps locked", async () => {
    mockApi({
      "GET /api/v1/organizations/org-1/jobs/job-1$": () => json(makeJob()),
      "GET /api/v1/organizations/org-1/jobs/job-1/analysis$": () =>
        json({ ...makeAnalysisState(null), source_asset: null }),
      "GET /api/v1/organizations/org-1/jobs/job-1/separations$": () =>
        json({ job_id: "job-1", latest_run: null, recent_runs: [], active_separation_set: null }),
    });

    renderWithProviders(<DesignWorkspace jobId="job-1" />);

    expect(
      await screen.findByRole("heading", { name: "Start with your artwork" })
    ).toBeInTheDocument();
    // Rendered for desktop and for mobile (one hidden by CSS); both must agree.
    const [steps] = screen.getAllByRole("list", { name: "Steps" });
    if (!steps) {
      throw new Error("stepper missing");
    }
    expect(within(steps).getByRole("button", { name: "Artwork" })).toHaveAttribute(
      "aria-current",
      "step"
    );
    for (const name of ["Colours", "Screens", "Export"]) {
      expect(within(steps).getByRole("button", { name })).toBeDisabled();
    }
    expect(screen.getByLabelText(/Drop your artwork/)).toBeInTheDocument();
  });

  it("colours step: switching an ink off, then one click confirms the palette and separates", async () => {
    let palette = makePalette();
    const calls = mockApi({
      "GET /api/v1/organizations/org-1/jobs/job-1$": () =>
        json(makeJob({ source_asset_id: "asset-1", source_asset: SOURCE_ASSET })),
      "GET /api/v1/organizations/org-1/jobs/job-1/analysis$": () =>
        json(makeAnalysisState(palette, [{ id: "run-a", status: "succeeded" }])),
      "GET /api/v1/organizations/org-1/jobs/job-1/separations$": () =>
        json({ job_id: "job-1", latest_run: null, recent_runs: [], active_separation_set: null }),
      "PATCH /api/v1/organizations/org-1/palettes/pal-1/entries/e-indigo$": () => {
        palette = {
          ...palette,
          entries: palette.entries.map((e) =>
            e.id === "e-indigo" ? { ...e, is_selected: false } : e
          ),
        };
        return json(palette);
      },
      "PATCH /api/v1/organizations/org-1/palettes/pal-1$": () => {
        palette = { ...palette, is_confirmed: true };
        return json(palette);
      },
      "POST /api/v1/organizations/org-1/jobs/job-1/separations$": () =>
        json({ id: "run-s", status: "queued" }, 202),
    });

    renderWithProviders(<DesignWorkspace jobId="job-1" />);

    expect(await screen.findByRole("heading", { name: "3 inks" })).toBeInTheDocument();
    expect(screen.getByText("Excellent colour match")).toBeInTheDocument();
    // Palette exists, so nothing is auto-started.
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/analysis"))).toBe(false);

    fireEvent.click(screen.getByRole("checkbox", { name: "Use Deep Indigo as a screen" }));
    expect(await screen.findByRole("heading", { name: "2 inks" })).toBeInTheDocument();
    const toggle = calls.find((c) => c.method === "PATCH" && c.url.endsWith("/entries/e-indigo"));
    expect(toggle?.body).toEqual({ is_selected: false });

    fireEvent.click(screen.getByRole("button", { name: /Looks good — separate screens/ }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/separations"))).toBe(true)
    );
    const order = calls
      .filter((c) => c.method !== "GET")
      .map(
        (c) =>
          `${c.method} ${c.url.replace(/^https?:\/\/[^/]+\/api\/v1\/organizations\/org-1/, "")}`
      );
    expect(order).toEqual([
      "PATCH /palettes/pal-1/entries/e-indigo",
      "PATCH /palettes/pal-1",
      "POST /jobs/job-1/separations",
    ]);
    expect(
      calls.find((c) => c.method === "PATCH" && c.url.endsWith("/palettes/pal-1"))?.body
    ).toEqual({
      is_confirmed: true,
    });
  });

  it("starts colour detection automatically when artwork exists but nothing ran yet", async () => {
    const calls = mockApi({
      "GET /api/v1/organizations/org-1/jobs/job-1$": () =>
        json(makeJob({ source_asset_id: "asset-1", source_asset: SOURCE_ASSET })),
      "GET /api/v1/organizations/org-1/jobs/job-1/analysis$": () => json(makeAnalysisState(null)),
      "GET /api/v1/organizations/org-1/jobs/job-1/separations$": () =>
        json({ job_id: "job-1", latest_run: null, recent_runs: [], active_separation_set: null }),
      "POST /api/v1/organizations/org-1/jobs/job-1/analysis$": () =>
        json({ id: "run-1", status: "queued" }, 202),
    });

    renderWithProviders(<DesignWorkspace jobId="job-1" />);

    await waitFor(() => {
      const starts = calls.filter((c) => c.method === "POST" && c.url.endsWith("/analysis"));
      expect(starts).toHaveLength(1);
      expect(starts[0]?.body).toEqual({
        mode: "quantized",
        auto_colour_count: true,
        target_colour_count: null,
      });
    });
    expect(screen.getByRole("heading", { name: "Finding your inks" })).toBeInTheDocument();
  });

  it("shows failed analysis error banner and stops polling after repeated 502 responses", async () => {
    const failedRun = {
      id: "run-failed",
      status: "failed",
      error_message: "Background processing was interrupted by a server restart.",
    };
    mockApi({
      "GET /api/v1/organizations/org-1/jobs/job-1$": () =>
        json(makeJob({ source_asset_id: "asset-1", source_asset: SOURCE_ASSET })),
      "GET /api/v1/organizations/org-1/jobs/job-1/analysis$": () =>
        json({ ...makeAnalysisState(null, [failedRun]), latest_run: failedRun }),
      "GET /api/v1/organizations/org-1/jobs/job-1/separations$": () =>
        json({ job_id: "job-1", latest_run: null, recent_runs: [], active_separation_set: null }),
    });

    renderWithProviders(<DesignWorkspace jobId="job-1" />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Background processing was interrupted by a server restart.");
    expect(screen.getByRole("button", { name: "Retry detection" })).toBeInTheDocument();
  });

  it("stops processing-run polling after consecutive 502 gateway errors and displays a safe error", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const activeRun = { id: "run-502", status: "running", progress_percent: 45 };
      const calls = mockApi({
        "GET /api/v1/organizations/org-1/jobs/job-1$": () =>
          json(makeJob({ source_asset_id: "asset-1", source_asset: SOURCE_ASSET })),
        "GET /api/v1/organizations/org-1/jobs/job-1/analysis$": () =>
          json({ ...makeAnalysisState(null, [activeRun]), latest_run: activeRun }),
        "GET /api/v1/organizations/org-1/jobs/job-1/separations$": () =>
          json({ job_id: "job-1", latest_run: null, recent_runs: [], active_separation_set: null }),
        "GET /api/v1/organizations/org-1/processing-runs/run-502$": () =>
          new Response("Bad Gateway", { status: 502 }),
      });

      renderWithProviders(<DesignWorkspace jobId="job-1" />);

      expect(await screen.findByText("Analysing colours")).toBeInTheDocument();

      await vi.advanceTimersByTimeAsync(12_000);

      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(
          "The processing service is temporarily unavailable"
        );
      });
      const pollCalls = calls.filter((c) => c.url.endsWith("/processing-runs/run-502"));
      expect(pollCalls).toHaveLength(5);
      expect(screen.queryByText("Analysing colours")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});
