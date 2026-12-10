import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import { ExportStep } from "@/features/studio/export-step";
import { planOutput } from "@/features/studio/export-resolution";
import type { ExportRecordItem, ExportResolutionInputs, JobExportState } from "@/types/api";

const BASE = "/api/v1/organizations/org-1";

function inputs(over: Partial<ExportResolutionInputs> = {}): ExportResolutionInputs {
  return {
    revision_id: "rev-1",
    canvas_width: 1910,
    canvas_height: 3294,
    source_pixel_scale: 1,
    embedded_dpi_x: null,
    embedded_dpi_y: null,
    assumed_source_dpi: 72,
    max_output_megapixels: 200,
    default_output_dpi: 300,
    ...over,
  };
}

function record(over: Partial<ExportRecordItem> = {}): ExportRecordItem {
  return {
    id: "exp-1",
    organization_id: "org-1",
    job_id: "job-1",
    revision_id: "rev-1",
    revision_number: 1,
    preflight_report_id: "pf-1",
    processing_run_id: "run-1",
    export_format: "psd_layered",
    status: "running",
    package_asset_id: null,
    manifest_asset_id: null,
    algorithm_version: "2",
    settings_json: {},
    warning_acknowledged: true,
    created_by_id: "u-1",
    completed_at: null,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    progress_percent: 62,
    progress_stage: "building_photoshop_layers",
    error_code: null,
    error_message: null,
    retry_count: 0,
    primary_filename: null,
    mime_type: null,
    file_size_bytes: null,
    checksum_sha256: null,
    deliverable_files_count: null,
    manifest_summary: null,
    download_available: false,
    retryable: false,
    ...over,
  };
}

function exportState(over: Partial<JobExportState> = {}): JobExportState {
  return {
    job_id: "job-1",
    current_revision_id: "rev-1",
    revisions: [],
    active_separation_set_id: "set-1",
    has_unsaved_editor_changes: false,
    is_working_draft: false,
    latest_preflight: null,
    preflight_reports: [],
    capabilities: [],
    exports: [],
    resolution_inputs: inputs(),
    ...over,
  };
}

const DONE = record({
  status: "succeeded",
  progress_percent: 100,
  progress_stage: "completed",
  primary_filename: "paisley_rev1_layered.psd",
  file_size_bytes: 187_000_000,
  download_available: true,
  package_asset_id: "asset-9",
});

interface Call {
  method: string;
  path: string;
  body: unknown;
}

function mockApi(routes: Record<string, () => unknown>): Call[] {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input.toString();
    const method = (init?.method ?? "GET").toUpperCase();
    const path = url.replace(/^https?:\/\/[^/]+/, "").replace(/\?.*$/, "");
    calls.push({
      method,
      path,
      body: typeof init?.body === "string" ? JSON.parse(init.body) : null,
    });
    const handler = routes[`${method} ${path}`];
    if (!handler) {
      return new Response(JSON.stringify({ error: { code: "NOT_FOUND", message: "nope" } }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(JSON.stringify(handler()), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  return calls;
}

function signedLink(exportId: string, token: string, expiresIn = 300) {
  return {
    export_id: exportId,
    download_url: `/api/v1/organizations/org-1/exports/${exportId}/download?token=${token}`,
    filename: "paisley_rev1_layered.psd",
    mime_type: "image/vnd.adobe.photoshop",
    file_size_bytes: 187_000_000,
    checksum_sha256: "0",
    expires_at: new Date(Date.now() + expiresIn * 1000).toISOString(),
    expires_in_seconds: expiresIn,
  };
}

function renderStep(state: JobExportState, onExported = vi.fn()) {
  return render(
    <ToastProvider>
      <ExportStep
        organizationId="org-1"
        jobId="job-1"
        revisionId="rev-1"
        exportState={state}
        preflight={null}
        preflightRunning={false}
        canExport
        canDownload
        onExported={onExported}
      />
    </ToastProvider>
  );
}

describe("Export: sizes up front, resumes running exports, downloads reliably", () => {
  let clicks: string[];
  beforeEach(() => {
    clicks = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement
    ) {
      clicks.push(this.href);
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("works out output sizes exactly like the server's plan_output_resolution", () => {
    // Reference values from engines.separation.resolution.plan_output_resolution.
    const at = (dpi: number | null, o: number | null, over: Partial<ExportResolutionInputs> = {}) =>
      planOutput(inputs(over), dpi, o);
    expect(at(300, null)).toMatchObject({
      ok: true,
      width: 7958,
      height: 13725,
      origin: "assumed",
    });
    expect(at(300, null).widthMm).toBeCloseTo(673.81, 1);
    expect(at(600, null)).toMatchObject({
      width: 1910,
      height: 3294,
      origin: "assumed_production",
    });
    expect(at(300, 300)).toMatchObject({ width: 1910, height: 3294, origin: "override" });
    expect(at(300, 300).heightMm).toBeCloseTo(278.89, 1);
    expect(at(300, 150)).toMatchObject({ width: 3820, height: 6588 });
    expect(at(1200, 72)).toMatchObject({ ok: false });
    expect(at(1200, 72).message).toMatch(/above the 200 MP limit/);
    expect(
      at(300, null, {
        canvas_width: 3820,
        canvas_height: 6588,
        embedded_dpi_x: 150,
        embedded_dpi_y: 150,
        source_pixel_scale: 2,
      })
    ).toMatchObject({ width: 3820, height: 6588, origin: "embedded", resampled: false });
    expect(
      at(300, null, {
        canvas_width: 1001,
        canvas_height: 777,
        embedded_dpi_x: 96,
        embedded_dpi_y: 96,
      })
    ).toMatchObject({ width: 3128, height: 2428 });
  });

  it("shows the output size, warns about a missing resolution and sends the real one", async () => {
    const calls = mockApi({
      [`POST ${BASE}/jobs/job-1/exports`]: () => DONE,
      [`POST ${BASE}/exports/exp-1/download-link`]: () => signedLink("exp-1", "t"),
    });
    renderStep(exportState());
    const size = screen.getByTestId("export-size");
    expect(size).toHaveTextContent("7,958 × 13,725 px · 109 MP · prints at 67 × 116 cm");
    expect(size).toHaveTextContent(/no resolution saved in it, so it is treated as 72 dpi/);
    expect(size).toHaveTextContent(/Large file/);

    fireEvent.change(screen.getByRole("combobox", { name: "Artwork resolution" }), {
      target: { value: "300" },
    });
    expect(size).toHaveTextContent("1,910 × 3,294 px · 6.3 MP · prints at 16 × 28 cm");
    expect(size).not.toHaveTextContent(/Large file/);

    fireEvent.click(screen.getByRole("button", { name: "Export Photoshop file" }));
    await waitFor(() => expect(clicks).toHaveLength(1));
    const create = calls.find((c) => c.method === "POST" && c.path.endsWith("/jobs/job-1/exports"));
    expect(create?.body).toMatchObject({ output_dpi: 300, source_dpi_override: 300 });
    // A quick export downloads by itself, and Download stays a real link to the signed file.
    expect(clicks[0]).toMatch(/\/exports\/exp-1\/download\?token=t$/);
    expect(await screen.findByRole("link", { name: /^Download \(/ })).toHaveAttribute(
      "href",
      expect.stringMatching(/download\?token=t$/)
    );
    // The auto-download and the link behind the button shared one signed link.
    expect(calls.filter((c) => c.path.endsWith("/download-link"))).toHaveLength(1);
  });

  it("blocks a resolution that is too large instead of failing after the click", () => {
    mockApi({});
    renderStep(exportState());
    fireEvent.click(screen.getByRole("radio", { name: "1200 dpi" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Artwork resolution" }), {
      target: { value: "72" },
    });
    expect(screen.getByTestId("export-size")).toHaveTextContent(/above the 200 MP limit/);
    expect(screen.getByRole("button", { name: "Export Photoshop file" })).toBeDisabled();
  });

  it("picks a running export back up after a reload and never auto-downloads it late", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let detail = record();
    mockApi({
      [`GET ${BASE}/exports/exp-1`]: () => detail,
      [`POST ${BASE}/exports/exp-1/download-link`]: () => signedLink("exp-1", "late"),
    });
    const onExported = vi.fn();
    renderStep(exportState({ exports: [record()] }), onExported);

    // The panel shows the export that is still running, with its real stage.
    expect(screen.getByText("Preparing: Photoshop file")).toBeInTheDocument();
    expect(screen.getByText("Building smooth layers and spot channels…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Exporting…" })).toBeDisabled();

    detail = DONE;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1300);
    });
    await waitFor(() => expect(screen.getByText("Ready to download")).toBeInTheDocument());
    expect(onExported).toHaveBeenCalled();
    // Not started from this page's click: no surprise download. Download is a real link to
    // a signed file, so the user's click is a download the browser never blocks.
    expect(clicks).toHaveLength(0);
    expect(await screen.findByRole("link", { name: /^Download \(/ })).toHaveAttribute(
      "href",
      expect.stringMatching(/exports\/exp-1\/download\?token=late$/)
    );
    expect((await screen.findAllByText(/is ready\. Click Download\./)).length).toBeGreaterThan(0);
  });

  it("keeps the Download link fresh, renews a lapsed one on click, auto-downloads only once", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let signed = 0;
    let made = 0;
    const calls = mockApi({
      [`POST ${BASE}/jobs/job-1/exports`]: () => {
        made += 1;
        return { ...DONE, id: `exp-${made}` };
      },
      [`POST ${BASE}/exports/exp-1/download-link`]: () => signedLink("exp-1", `s${++signed}`),
      [`POST ${BASE}/exports/exp-2/download-link`]: () => signedLink("exp-2", `s${++signed}`),
    });
    renderStep(exportState());
    const linkCalls = () => calls.filter((c) => c.path.endsWith("/download-link")).length;
    const downloadLink = () => screen.getByRole("link", { name: /^Download \(/ });

    fireEvent.click(screen.getByRole("button", { name: "Export Photoshop file" }));
    await waitFor(() => expect(clicks).toHaveLength(1));
    expect(await screen.findByRole("link", { name: /^Download \(/ })).toHaveAttribute(
      "href",
      expect.stringMatching(/token=s1$/)
    );

    // Signed links last 5 minutes: a new one is fetched before the old one lapses.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(256_000);
    });
    await waitFor(() =>
      expect(downloadLink()).toHaveAttribute("href", expect.stringMatching(/token=s2$/))
    );

    // The computer slept past the renewal: the click fetches a new link before downloading.
    vi.setSystemTime(Date.now() + 10 * 60_000);
    const before = linkCalls();
    fireEvent.click(downloadLink());
    await waitFor(() => expect(clicks).toHaveLength(2));
    expect(linkCalls()).toBe(before + 1);
    expect(clicks[1]).toMatch(/exports\/exp-1\/download\?token=s3$/);

    // A second quick export is not downloaded by script (browsers block a page's second
    // automatic download): it says it's ready and its link waits for the click.
    fireEvent.click(screen.getByRole("button", { name: "Export Photoshop file" }));
    await waitFor(() =>
      expect(downloadLink()).toHaveAttribute("href", expect.stringMatching(/exports\/exp-2\//))
    );
    expect(clicks).toHaveLength(2);
    expect((await screen.findAllByText(/is ready\. Click Download\./)).length).toBeGreaterThan(0);
  });
});
