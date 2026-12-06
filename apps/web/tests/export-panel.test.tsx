import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import { ExportPanel } from "@/features/projects/export-panel";
import type {
  ArtworkAssetItem,
  ExportRecordItem,
  JobDetail,
  JobExportState,
  PreflightReportItem,
  RevisionItem,
} from "@/types/api";

function makeSourceAsset(): ArtworkAssetItem {
  return {
    id: "asset-1",
    organization_id: "org-1",
    job_id: "job-1",
    asset_type: "source_original",
    original_filename: "paisley_print.png",
    mime_type: "image/png",
    file_size_bytes: 14000,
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
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
  };
}

function makeJob(): JobDetail {
  const asset = makeSourceAsset();
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: "Silk Autumn",
    project_status: "active",
    name: "Paisley Runner",
    customer_reference: "JOB-11",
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
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    source_asset: asset,
    assets: [asset],
    preserved_source_assets: [],
  };
}

function makeRevision(): RevisionItem {
  return {
    id: "rev-2",
    organization_id: "org-1",
    job_id: "job-1",
    revision_number: 2,
    parent_revision_id: "rev-1",
    source_asset_id: "asset-1",
    source_checksum_sha256: "b".repeat(64),
    status: "draft",
    algorithm_name: "deterministic_pixel_separation",
    algorithm_version: "1.0.0",
    settings_json: {},
    notes: "Saved revision",
    is_locked: false,
    created_by_id: "u-1",
    approved_by_id: null,
    approved_at: null,
    created_at: "2026-12-01T11:00:00Z",
    updated_at: "2026-12-01T11:00:00Z",
  };
}

function makeBaseExportState(overrides: Partial<JobExportState> = {}): JobExportState {
  return {
    job_id: "job-1",
    current_revision_id: "rev-2",
    revisions: [makeRevision()],
    active_separation_set_id: "set-2",
    has_unsaved_editor_changes: false,
    is_working_draft: false,
    latest_preflight: null,
    preflight_reports: [],
    capabilities: [
      {
        format_key: "png_plates",
        label: "Aligned PNG Plates",
        description: "Per-plate aligned PNG files",
        enabled: true,
        disabled_reason: null,
      },
      {
        format_key: "zip_bundle",
        label: "ZIP Package Bundle",
        description: "Complete archive",
        enabled: true,
        disabled_reason: null,
      },
      {
        format_key: "tiff_plates",
        label: "TIFF Plates (Awaiting Contract)",
        description: "TIFF plate export",
        enabled: false,
        disabled_reason:
          "Disabled until first export contract confirms TIFF encoding settings (CONF-05 / FR-EXP-002).",
      },
      {
        format_key: "psd_layered",
        label: "Layered / Multichannel PSD (Release 2)",
        description: "PSD export",
        enabled: false,
        disabled_reason:
          "Deferred to Release 2 pending downstream Photoshop/RIP validation (FR-EXP-012).",
      },
    ],
    exports: [],
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Phase 11 ExportPanel Workflow", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("blocks export cleanly on unsaved working draft and displays disabled TIFF/PSD options", async () => {
    vi.spyOn(global, "fetch").mockResolvedValue(
      jsonResponse(makeBaseExportState({ has_unsaved_editor_changes: true }))
    );

    render(
      <ToastProvider>
        <ExportPanel
          organizationId="org-1"
          job={makeJob()}
          canRunPreflight={true}
          canCreateExport={true}
          canDownloadExport={true}
          canView={true}
          hasUnsavedEditorChanges={true}
        />
      </ToastProvider>
    );

    expect(await screen.findByText(/Unsaved Plate Edits Detected/i)).toBeInTheDocument();
    expect(screen.getByText(/TIFF Plates \(Awaiting Contract\)/i)).toBeInTheDocument();
    expect(screen.getByText(/CONF-05/i)).toBeInTheDocument();
    expect(screen.getByText(/Layered \/ Multichannel PSD/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run Preflight" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Create Export Deliverables" })).toBeDisabled();
  });

  it("runs preflight, enforces warning acknowledgement, creates export, and triggers signed download", async () => {
    let report: PreflightReportItem | null = null;
    let exportRecord: ExportRecordItem | null = null;
    const requestedUrls: string[] = [];

    const warnReport: PreflightReportItem = {
      id: "pf-warn-1",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: "rev-2",
      revision_number: 2,
      processing_run_id: null,
      overall_status: "warning",
      error_count: 0,
      warning_count: 1,
      has_blocking_errors: false,
      checks_json: {},
      checks: [
        {
          check_id: "PF-EMPTY-001",
          status: "warning",
          message: "Plate 'Gold' contains zero active pixels (empty plate).",
          plate_id: "plate-2",
          affected_asset: "plate:Gold",
          recommended_action: "Verify empty plate before export.",
          blocks_export: false,
        },
      ],
      disclaimer:
        "Generic structural preflight checks only; not physical press-quality certification.",
      report_asset_id: null,
      created_by_id: "u-1",
      created_at: "2026-12-01T12:00:00Z",
      updated_at: "2026-12-01T12:00:00Z",
    };

    const doneExport: ExportRecordItem = {
      id: "exp-1",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: "rev-2",
      revision_number: 2,
      preflight_report_id: "pf-warn-1",
      processing_run_id: "run-exp-1",
      export_format: "zip_bundle",
      status: "succeeded",
      package_asset_id: "pkg-1",
      manifest_asset_id: "man-1",
      algorithm_version: "1.0.0",
      settings_json: {},
      warning_acknowledged: true,
      created_by_id: "u-1",
      completed_at: "2026-12-01T12:05:00Z",
      created_at: "2026-12-01T12:04:00Z",
      updated_at: "2026-12-01T12:05:00Z",
      progress_percent: 100,
      progress_stage: "completed",
      error_code: null,
      error_message: null,
      retry_count: 0,
      primary_filename: "paisley_runner_rev2_deliverables.zip",
      mime_type: "application/zip",
      file_size_bytes: 4096,
      checksum_sha256: "f".repeat(64),
      deliverable_files_count: 7,
      manifest_summary: {
        canvas: { width: 40, height: 20 },
        plate_count: 2,
      },
      download_available: true,
      retryable: false,
    };

    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      requestedUrls.push(`${method} ${url}`);
      if (method === "GET" && url.endsWith("/exports")) {
        return jsonResponse(
          makeBaseExportState({
            latest_preflight: report,
            preflight_reports: report ? [report] : [],
            exports: exportRecord ? [exportRecord] : [],
          })
        );
      }
      if (method === "POST" && url.includes("/revisions/rev-2/preflight")) {
        report = warnReport;
        return jsonResponse(warnReport, 201);
      }
      if (method === "POST" && url.endsWith("/exports")) {
        exportRecord = doneExport;
        return jsonResponse(doneExport, 202);
      }
      if (method === "POST" && url.includes("/download-link")) {
        return jsonResponse({
          export_id: "exp-1",
          download_url: "/api/v1/organizations/org-1/exports/exp-1/download?token=signed.tok",
          filename: "paisley_runner_rev2_deliverables.zip",
          mime_type: "application/zip",
          file_size_bytes: 4096,
          checksum_sha256: "f".repeat(64),
          expires_at: "2026-12-01T12:10:00Z",
          expires_in_seconds: 300,
        });
      }
      return jsonResponse({}, 404);
    });

    render(
      <ToastProvider>
        <ExportPanel
          organizationId="org-1"
          job={makeJob()}
          canRunPreflight={true}
          canCreateExport={true}
          canDownloadExport={true}
          canView={true}
        />
      </ToastProvider>
    );

    const pfBtn = await screen.findByRole("button", { name: "Run Preflight" });
    expect(screen.getByRole("button", { name: "Create Export Deliverables" })).toBeDisabled();

    fireEvent.click(pfBtn);
    expect(await screen.findByText(/PF-EMPTY-001/i)).toBeInTheDocument();

    // Still disabled until warning is explicitly acknowledged
    const exportBtn = screen.getByRole("button", { name: "Create Export Deliverables" });
    expect(exportBtn).toBeDisabled();

    const ackCheckbox = screen.getByLabelText(/Acknowledge preflight warnings before export/i);
    fireEvent.click(ackCheckbox);
    expect(exportBtn).not.toBeDisabled();

    fireEvent.click(exportBtn);
    expect(
      await screen.findByText("paisley_runner_rev2_deliverables.zip")
    ).toBeInTheDocument();
    expect(screen.getByText(/40x20 px/i)).toBeInTheDocument();

    const dlBtn = screen.getByRole("button", { name: "Download Package" });
    fireEvent.click(dlBtn);
    await waitFor(() => {
      expect(screen.getByText(/expires in 300s/i)).toBeInTheDocument();
    });
    expect(requestedUrls.some((u) => u.includes("/download-link"))).toBe(true);
  });

  it("supports retry on failed exports and enforces read-only viewer download capability", async () => {
    const failedExp: ExportRecordItem = {
      id: "exp-fail",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: "rev-2",
      revision_number: 2,
      preflight_report_id: "pf-1",
      processing_run_id: "run-fail",
      export_format: "zip_bundle",
      status: "failed",
      package_asset_id: null,
      manifest_asset_id: null,
      algorithm_version: "1.0.0",
      settings_json: {},
      warning_acknowledged: false,
      created_by_id: "u-1",
      completed_at: "2026-12-01T12:05:00Z",
      created_at: "2026-12-01T12:04:00Z",
      updated_at: "2026-12-01T12:05:00Z",
      progress_percent: 50,
      progress_stage: "failed",
      error_code: "EXPORT_INTEGRITY_FAILED",
      error_message: "Export ZIP integrity validation failed.",
      retry_count: 0,
      primary_filename: null,
      mime_type: null,
      file_size_bytes: null,
      checksum_sha256: null,
      deliverable_files_count: null,
      manifest_summary: null,
      download_available: false,
      retryable: true,
    };

    const retriedExp: ExportRecordItem = {
      ...failedExp,
      id: "exp-retry-1",
      status: "queued",
      error_code: null,
      error_message: null,
      retry_count: 1,
      progress_percent: 0,
      progress_stage: "queued",
      retryable: false,
    };

    let retried = false;
    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "GET" && url.endsWith("/exports")) {
        return jsonResponse(
          makeBaseExportState({
            exports: retried ? [retriedExp, failedExp] : [failedExp],
          })
        );
      }
      if (method === "POST" && url.includes("/exports/exp-fail/retry")) {
        retried = true;
        return jsonResponse(retriedExp, 202);
      }
      return jsonResponse({}, 404);
    });

    render(
      <ToastProvider>
        <ExportPanel
          organizationId="org-1"
          job={makeJob()}
          canRunPreflight={true}
          canCreateExport={true}
          canDownloadExport={true}
          canView={true}
        />
      </ToastProvider>
    );

    expect(
      await screen.findByText(/\(EXPORT_INTEGRITY_FAILED\) Export ZIP integrity validation failed\./i)
    ).toBeInTheDocument();
    const retryBtn = screen.getByRole("button", { name: "Retry Export" });
    fireEvent.click(retryBtn);

    await waitFor(() => {
      expect(screen.getByText(/Retry #1/i)).toBeInTheDocument();
    });
  });

  it("hides preflight and export creation controls for read-only Viewer while keeping downloads", async () => {
    const completedExp: ExportRecordItem = {
      id: "exp-ok",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: "rev-2",
      revision_number: 2,
      preflight_report_id: "pf-1",
      processing_run_id: "run-ok",
      export_format: "zip_bundle",
      status: "succeeded",
      package_asset_id: "pkg-ok",
      manifest_asset_id: "man-ok",
      algorithm_version: "1.0.0",
      settings_json: {},
      warning_acknowledged: false,
      created_by_id: "u-1",
      completed_at: "2026-12-01T12:05:00Z",
      created_at: "2026-12-01T12:04:00Z",
      updated_at: "2026-12-01T12:05:00Z",
      progress_percent: 100,
      progress_stage: "completed",
      error_code: null,
      error_message: null,
      retry_count: 0,
      primary_filename: "paisley_rev2.zip",
      mime_type: "application/zip",
      file_size_bytes: 2048,
      checksum_sha256: "e".repeat(64),
      deliverable_files_count: 5,
      manifest_summary: null,
      download_available: true,
      retryable: false,
    };

    vi.spyOn(global, "fetch").mockResolvedValue(
      jsonResponse(makeBaseExportState({ exports: [completedExp] }))
    );

    render(
      <ToastProvider>
        <ExportPanel
          organizationId="org-1"
          job={makeJob()}
          canRunPreflight={false}
          canCreateExport={false}
          canDownloadExport={true}
          canView={true}
        />
      </ToastProvider>
    );

    expect(await screen.findByText("paisley_rev2.zip")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run Preflight/i })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Create Export Deliverables" })
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download Package" })).toBeInTheDocument();
  });

  it("supports selecting Layered RGB PSD (.psd) deliverable mode and reference background option", async () => {
    let submittedPayload: Record<string, unknown> | null = null;
    const okPreflight: PreflightReportItem = {
      id: "pf-psd-ok",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: "rev-2",
      revision_number: 2,
      processing_run_id: null,
      overall_status: "pass",
      error_count: 0,
      warning_count: 0,
      has_blocking_errors: false,
      checks_json: {},
      checks: [],
      disclaimer:
        "Generic structural preflight checks only; not physical press-quality certification.",
      report_asset_id: null,
      created_by_id: "u-1",
      created_at: "2026-12-01T12:00:00Z",
      updated_at: "2026-12-01T12:00:00Z",
    };

    const psdDone: ExportRecordItem = {
      id: "exp-psd-1",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: "rev-2",
      revision_number: 2,
      preflight_report_id: "pf-psd-ok",
      processing_run_id: "run-psd-1",
      export_format: "psd_layered",
      status: "succeeded",
      package_asset_id: "pkg-psd-1",
      manifest_asset_id: "man-psd-1",
      algorithm_version: "1.1.0",
      settings_json: {},
      warning_acknowledged: false,
      created_by_id: "u-1",
      completed_at: "2026-12-01T12:06:00Z",
      created_at: "2026-12-01T12:05:00Z",
      updated_at: "2026-12-01T12:06:00Z",
      progress_percent: 100,
      progress_stage: "completed",
      error_code: null,
      error_message: null,
      retry_count: 0,
      primary_filename: "paisley_runner_rev2_layered.psd",
      mime_type: "image/vnd.adobe.photoshop",
      file_size_bytes: 12288,
      checksum_sha256: "d".repeat(64),
      deliverable_files_count: 1,
      manifest_summary: { canvas: { width: 40, height: 20 }, plate_count: 2 },
      download_available: true,
      retryable: false,
    };

    let created = false;
    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "GET" && url.endsWith("/exports")) {
        return jsonResponse(
          makeBaseExportState({
            latest_preflight: okPreflight,
            preflight_reports: [okPreflight],
            capabilities: [
              {
                format_key: "png_plates",
                label: "Aligned PNG Plates",
                description: "PNG plates",
                enabled: true,
                disabled_reason: null,
              },
              {
                format_key: "psd_layered",
                label: "Layered RGB PSD (.psd)",
                description: "Editable RGB layer per separated colour for Adobe Photoshop",
                enabled: true,
                disabled_reason: null,
              },
              {
                format_key: "psd_multichannel",
                label: "Multichannel / Spot-Channel PSD (Release 2)",
                description: "Spot channels",
                enabled: false,
                disabled_reason:
                  "Separate Release 2 workflow pending downstream Photoshop/RIP validation (FR-EXP-012 / TS-111).",
              },
              {
                format_key: "tiff_plates",
                label: "TIFF Plates (Awaiting Contract)",
                description: "TIFF plate export",
                enabled: false,
                disabled_reason: "CONF-05",
              },
            ],
            exports: created ? [psdDone] : [],
          })
        );
      }
      if (method === "POST" && url.endsWith("/exports")) {
        submittedPayload = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        created = true;
        return jsonResponse(psdDone, 202);
      }
      return jsonResponse({}, 404);
    });

    render(
      <ToastProvider>
        <ExportPanel
          organizationId="org-1"
          job={makeJob()}
          canRunPreflight={true}
          canCreateExport={true}
          canDownloadExport={true}
          canView={true}
        />
      </ToastProvider>
    );

    const modeSelect = await screen.findByLabelText("Deliverable Mode");
    expect(screen.getByText(/Multichannel \/ Spot-Channel PSD \(Release 2\)/i)).toBeInTheDocument();

    fireEvent.change(modeSelect, { target: { value: "psd_layered" } });
    expect(
      screen.getByText(/Standalone Adobe Photoshop Layered RGB PSD \(\.psd\)/i)
    ).toBeInTheDocument();

    const bgCheckbox = screen.getByLabelText(/PSD Reference Background/i);
    expect(bgCheckbox).not.toBeDisabled();
    fireEvent.click(bgCheckbox);

    fireEvent.click(screen.getByRole("button", { name: "Create Export Deliverables" }));

    expect(
      await screen.findByText("paisley_runner_rev2_layered.psd")
    ).toBeInTheDocument();
    expect(submittedPayload).toMatchObject({
      export_format: "psd_layered",
      include_psd_layered: true,
      psd_include_background: true,
      include_zip_bundle: false,
    });
  });

  it("supports standalone Multichannel Spot-Channel PSD selection with spot mode and solidity", async () => {
    const okPreflight: PreflightReportItem = {
      id: "pf-mc-ok",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: "rev-2",
      revision_number: 2,
      processing_run_id: null,
      overall_status: "pass",
      error_count: 0,
      warning_count: 0,
      has_blocking_errors: false,
      checks_json: {},
      checks: [],
      disclaimer:
        "Generic structural preflight checks only; not physical press-quality certification.",
      report_asset_id: null,
      created_by_id: "u-1",
      created_at: "2026-12-01T12:00:00Z",
      updated_at: "2026-12-01T12:00:00Z",
    };

    const mcDone: ExportRecordItem = {
      id: "exp-mc-1",
      organization_id: "org-1",
      job_id: "job-1",
      revision_id: "rev-2",
      revision_number: 2,
      preflight_report_id: "pf-mc-ok",
      processing_run_id: "run-mc-1",
      export_format: "psd_multichannel",
      status: "succeeded",
      package_asset_id: "pkg-mc-1",
      manifest_asset_id: "man-mc-1",
      algorithm_version: "1.2.0",
      settings_json: {},
      warning_acknowledged: false,
      created_by_id: "u-1",
      completed_at: "2026-12-01T12:06:00Z",
      created_at: "2026-12-01T12:05:00Z",
      updated_at: "2026-12-01T12:06:00Z",
      progress_percent: 100,
      progress_stage: "completed",
      error_code: null,
      error_message: null,
      retry_count: 0,
      primary_filename: "paisley_runner_rev2_multichannel_spot.psd",
      mime_type: "image/vnd.adobe.photoshop",
      file_size_bytes: 10240,
      checksum_sha256: "e".repeat(64),
      deliverable_files_count: 1,
      manifest_summary: { canvas: { width: 40, height: 20 }, plate_count: 2 },
      download_available: true,
      retryable: false,
    };

    let created = false;
    let submittedPayload: Record<string, unknown> | null = null;
    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "GET" && url.includes("/exports")) {
        return jsonResponse(
          makeBaseExportState({
            latest_preflight: okPreflight,
            preflight_reports: [okPreflight],
            capabilities: [
              {
                format_key: "png_plates",
                label: "Aligned PNG Plates",
                description: "PNG plates",
                enabled: true,
                disabled_reason: null,
              },
              {
                format_key: "psd_layered",
                label: "Layered RGB PSD (.psd)",
                description: "Editable RGB layer per separated colour for Adobe Photoshop",
                enabled: true,
                disabled_reason: null,
              },
              {
                format_key: "psd_multichannel",
                label: "Multichannel Spot-Channel PSD (.psd)",
                description: "Named Spot Ink Channel per palette colour in Photoshop Channels",
                enabled: true,
                disabled_reason: null,
              },
              {
                format_key: "tiff_plates",
                label: "TIFF Plates (Awaiting Contract)",
                description: "TIFF plate export",
                enabled: false,
                disabled_reason: "CONF-05",
              },
            ],
            exports: created ? [mcDone] : [],
          })
        );
      }
      if (method === "POST" && url.endsWith("/exports")) {
        submittedPayload = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        created = true;
        return jsonResponse(mcDone, 202);
      }
      return jsonResponse({}, 404);
    });

    render(
      <ToastProvider>
        <ExportPanel
          organizationId="org-1"
          job={makeJob()}
          canRunPreflight={true}
          canCreateExport={true}
          canDownloadExport={true}
          canView={true}
        />
      </ToastProvider>
    );

    const modeSelect = await screen.findByLabelText("Deliverable Mode");
    expect(
      screen.getByText(/Adobe Photoshop Channels Panel Tip/i)
    ).toBeInTheDocument();
    fireEvent.change(modeSelect, { target: { value: "psd_multichannel" } });
    expect(
      screen.getByText(/Standalone Adobe Photoshop Multichannel Spot-Channel PSD \(\.psd\)/i)
    ).toBeInTheDocument();

    const channelStructureSelect = screen.getByLabelText("Spot Channel Structure");
    fireEvent.change(channelStructureSelect, { target: { value: "rgb_plus_spot" } });

    const solidityInput = screen.getByLabelText("Spot Ink Solidity (%)");
    fireEvent.change(solidityInput, { target: { value: "92" } });

    fireEvent.click(screen.getByRole("button", { name: "Create Export Deliverables" }));

    expect(
      await screen.findByText("paisley_runner_rev2_multichannel_spot.psd")
    ).toBeInTheDocument();
    expect(submittedPayload).toMatchObject({
      export_format: "psd_multichannel",
      include_psd_multichannel: true,
      include_psd_layered: false,
      psd_spot_channel_mode: "rgb_plus_spot",
      psd_spot_solidity: 92,
      include_zip_bundle: false,
    });
  });
});
