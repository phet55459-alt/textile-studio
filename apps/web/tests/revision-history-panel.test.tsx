import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import { describeActivityEvent } from "@/features/projects/formatters";
import { RevisionHistoryPanel } from "@/features/projects/revision-history-panel";
import type {
  JobDetail,
  JobRevisionsState,
  RevisionDetailResponse,
  RevisionHistoryItem,
  RevisionRestoreResponse,
} from "@/types/api";

function makeJob(): JobDetail {
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: "Heritage Weaves",
    project_status: "active",
    name: "Jacquard Medallion",
    customer_reference: "JOB-12",
    workflow_type: "colour_layers",
    status: "processing",
    notes: null,
    source_asset_id: "asset-1",
    current_revision_id: "rev-3",
    created_by_id: "u-1",
    assigned_to_id: null,
    created_by: { id: "u-1", full_name: "Prepress Lead", email: "lead@atelier.test" },
    assigned_to: null,
    asset_count: 1,
    allowed_next_statuses: ["needs_review"],
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-02T10:00:00Z",
    source_asset: null,
    assets: [],
    preserved_source_assets: [],
  };
}

function makeRevisionItem(
  overrides: Partial<RevisionHistoryItem> & Pick<RevisionHistoryItem, "id" | "revision_number">
): RevisionHistoryItem {
  return {
    organization_id: "org-1",
    job_id: "job-1",
    parent_revision_id: null,
    source_asset_id: "asset-1",
    source_filename: "medallion.png",
    source_checksum_sha256: "a".repeat(64),
    palette_id: "pal-1",
    separation_set_id: "sep-1",
    status: "draft",
    algorithm_name: "deterministic_pixel_separation",
    algorithm_version: "1.0.0",
    settings_json: {},
    change_type: "separation_generated",
    change_summary: `Revision #${overrides.revision_number}`,
    notes: null,
    is_locked: false,
    is_current: false,
    is_latest: false,
    is_working_draft: false,
    has_unsaved_edits: false,
    can_restore: true,
    created_by: { id: "u-1", full_name: "Prepress Lead", email: "lead@atelier.test" },
    approved_by: null,
    approved_at: null,
    plate_count: 2,
    edit_operation_count: 0,
    preflight_count: 1,
    latest_preflight_status: "pass",
    export_count: 0,
    latest_export_format: null,
    latest_export_status: null,
    created_at: "2026-12-02T09:00:00Z",
    updated_at: "2026-12-02T09:00:00Z",
    ...overrides,
  };
}

function makeDetail(item: RevisionHistoryItem): RevisionDetailResponse {
  return {
    revision: item,
    source_asset: {
      id: "asset-1",
      organization_id: "org-1",
      job_id: "job-1",
      asset_type: "source_original",
      original_filename: item.source_filename ?? "medallion.png",
      mime_type: "image/png",
      file_size_bytes: 20480,
      width: 64,
      height: 48,
      pixel_count: 3072,
      colour_mode: "RGBA",
      has_alpha: true,
      embedded_dpi_x: 300,
      embedded_dpi_y: 300,
      checksum_sha256: "a".repeat(64),
      is_immutable: true,
      preview_asset_id: null,
      preview_status: "ready",
      preview_error: null,
      is_active: true,
      created_by_id: "u-1",
      created_at: "2026-12-01T10:00:00Z",
      updated_at: "2026-12-01T10:00:00Z",
    },
    palette: {
      id: "pal-1",
      name: "Autumn Palette",
      analysis_mode: "quantized",
      is_confirmed: true,
      colour_count: 2,
      algorithm_version: "2.1.0",
    },
    separation_set_id: item.separation_set_id,
    canvas_width: 64,
    canvas_height: 48,
    plates: [
      {
        id: "plate-1",
        organization_id: "org-1",
        separation_set_id: "sep-1",
        palette_entry_id: null,
        mask_asset_id: "mask-1",
        name: "Navy Ground",
        colour_hex: "#18366F",
        rgb_r: 24,
        rgb_g: 54,
        rgb_b: 111,
        canvas_width: 64,
        canvas_height: 48,
        origin_x: 0,
        origin_y: 0,
        is_visible: true,
        sort_order: 0,
        swatch_metadata_json: {},
        created_at: "2026-12-02T09:00:00Z",
        updated_at: "2026-12-02T09:00:00Z",
      },
      {
        id: "plate-2",
        organization_id: "org-1",
        separation_set_id: "sep-1",
        palette_entry_id: null,
        mask_asset_id: "mask-2",
        name: "Antique Gold",
        colour_hex: "#B89A58",
        rgb_r: 184,
        rgb_g: 154,
        rgb_b: 88,
        canvas_width: 64,
        canvas_height: 48,
        origin_x: 0,
        origin_y: 0,
        is_visible: true,
        sort_order: 1,
        swatch_metadata_json: {},
        created_at: "2026-12-02T09:00:00Z",
        updated_at: "2026-12-02T09:00:00Z",
      },
    ],
    edit_operations: [],
    preflight_reports: [],
    exports: [],
    activity_events: [
      {
        id: "ev-1",
        organization_id: "org-1",
        actor_user_id: "u-1",
        actor_name: "Prepress Lead",
        actor_email: "lead@atelier.test",
        actor_type: "user",
        action: "preflight_run",
        entity_type: "preflight_report",
        entity_id: "pf-1",
        outcome: "success",
        metadata_json: {
          job_id: "job-1",
          revision_number: item.revision_number,
          overall_status: "pass",
          error_count: 0,
          warning_count: 0,
        },
        created_at: "2026-12-02T09:05:00Z",
      },
    ],
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Phase 12 RevisionHistoryPanel & activity formatters", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders ordered revisions, blocks restore on drafts, and performs non-destructive restore", async () => {
    const rev3Draft = makeRevisionItem({
      id: "rev-3",
      revision_number: 3,
      parent_revision_id: "rev-2",
      change_type: "edit_draft",
      change_summary: "Working edit draft (Rev #3)",
      is_current: true,
      is_latest: false,
      is_working_draft: true,
      has_unsaved_edits: true,
      can_restore: false,
    });
    const rev2Saved = makeRevisionItem({
      id: "rev-2",
      revision_number: 2,
      parent_revision_id: "rev-1",
      change_type: "plate_edits_saved",
      change_summary: "Saved plate edits",
      is_current: false,
      is_latest: true,
      edit_operation_count: 2,
    });
    const rev1Baseline = makeRevisionItem({
      id: "rev-1",
      revision_number: 1,
      change_type: "separation_generated",
      change_summary: "Generated 2 separation plates (exact_rgb)",
      is_current: false,
      is_latest: false,
    });

    const initialState: JobRevisionsState = {
      job_id: "job-1",
      current_revision_id: "rev-3",
      latest_revision_id: "rev-2",
      has_working_draft: true,
      revisions: [rev3Draft, rev2Saved, rev1Baseline],
    };

    const rev4Restored = makeRevisionItem({
      id: "rev-4",
      revision_number: 4,
      parent_revision_id: "rev-1",
      change_type: "revision_restored",
      change_summary: "Restored from Rev #1",
      notes: "Revert after client feedback",
      is_current: true,
      is_latest: true,
    });

    const onRestored = vi.fn();
    let restorePostedPayload: unknown = null;

    vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/revisions")) {
        return jsonResponse(initialState);
      }
      if (url.endsWith("/revisions/rev-3")) {
        return jsonResponse(makeDetail(rev3Draft));
      }
      if (url.endsWith("/revisions/rev-1") && (!init?.method || init.method === "GET")) {
        return jsonResponse(makeDetail(rev1Baseline));
      }
      if (url.endsWith("/revisions/rev-4")) {
        return jsonResponse(makeDetail(rev4Restored));
      }
      if (url.endsWith("/revisions/rev-1/restore") && init?.method === "POST") {
        restorePostedPayload = init.body ? JSON.parse(String(init.body)) : null;
        const nextState: JobRevisionsState = {
          job_id: "job-1",
          current_revision_id: "rev-4",
          latest_revision_id: "rev-4",
          has_working_draft: true,
          revisions: [
            rev4Restored,
            { ...rev3Draft, is_current: false },
            { ...rev2Saved, is_latest: false },
            rev1Baseline,
          ],
        };
        const response: RevisionRestoreResponse = {
          restored_revision: rev4Restored,
          source_revision_id: "rev-1",
          source_revision_number: 1,
          revisions_state: nextState,
        };
        return jsonResponse(response, 201);
      }
      return jsonResponse({ detail: `Unhandled url ${url}` }, 404);
    });

    render(
      <ToastProvider>
        <RevisionHistoryPanel
          organizationId="org-1"
          job={makeJob()}
          canView={true}
          canRestore={true}
          onRevisionRestored={onRestored}
        />
      </ToastProvider>
    );

    expect(await screen.findByText("Working draft active")).toBeInTheDocument();
    expect(screen.getByText("Latest Saved")).toBeInTheDocument();
    expect(
      await screen.findByText("Save or discard draft before restoring")
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Restore as New Revision" })).not.toBeInTheDocument();

    // Select Rev #1 and inspect details + trigger Restore
    fireEvent.click(screen.getByRole("button", { name: /^Rev #1\b/i }));
    expect(await screen.findByText("Autumn Palette (2 colours)")).toBeInTheDocument();
    expect(screen.getByText("Navy Ground")).toBeInTheDocument();
    expect(screen.getByText("Ran preflight on Rev #1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Restore as New Revision" }));
    const noteInput = await screen.findByLabelText("Restoration note (optional)");
    fireEvent.change(noteInput, { target: { value: "Revert after client feedback" } });

    const confirmButtons = screen.getAllByRole("button", { name: "Restore as New Revision" });
    const confirmBtn = confirmButtons[confirmButtons.length - 1];
    expect(confirmBtn).toBeDefined();
    if (confirmBtn) {
      fireEvent.click(confirmBtn);
    }

    await waitFor(() => {
      expect(onRestored).toHaveBeenCalledTimes(1);
    });
    expect(restorePostedPayload).toEqual({ notes: "Revert after client feedback" });
    // All previous revisions remain intact alongside Rev #4
    expect(screen.getByText(/Restored from Rev #1/i)).toBeInTheDocument();
    expect(screen.getByText("Saved plate edits")).toBeInTheDocument();
  });

  it("hides restore action for read-only Viewer users", async () => {
    const rev2 = makeRevisionItem({
      id: "rev-2",
      revision_number: 2,
      is_current: true,
      is_latest: true,
    });
    const rev1 = makeRevisionItem({
      id: "rev-1",
      revision_number: 1,
      change_summary: "Initial upload",
      is_current: false,
      is_latest: false,
    });

    vi.spyOn(global, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/revisions")) {
        return jsonResponse({
          job_id: "job-1",
          current_revision_id: "rev-2",
          latest_revision_id: "rev-2",
          has_working_draft: false,
          revisions: [rev2, rev1],
        });
      }
      if (url.endsWith("/revisions/rev-1")) {
        return jsonResponse(makeDetail(rev1));
      }
      return jsonResponse(makeDetail(rev2));
    });

    render(
      <ToastProvider>
        <RevisionHistoryPanel
          organizationId="org-1"
          job={makeJob()}
          canView={true}
          canRestore={false}
        />
      </ToastProvider>
    );

    expect(await screen.findByText("Read-only access")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Rev #1/i }));
    expect(await screen.findByText("Autumn Palette (2 colours)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Restore as New Revision" })).not.toBeInTheDocument();
  });

  it("formats preflight_run and revision_restored activity summaries cleanly", () => {
    const pfSummary = describeActivityEvent({
      id: "e1",
      organization_id: "o1",
      actor_user_id: "u1",
      actor_name: "Op",
      actor_email: "op@x.test",
      actor_type: "user",
      action: "preflight_run",
      entity_type: "preflight_report",
      entity_id: "pf1",
      outcome: "success",
      metadata_json: {
        job_id: "j1",
        revision_number: 4,
        overall_status: "warning",
        error_count: 0,
        warning_count: 1,
      },
      created_at: "2026-12-02T10:00:00Z",
    });
    expect(pfSummary.title).toBe("Ran preflight on Rev #4");
    expect(pfSummary.detail).toContain("WARNING");
    expect(pfSummary.variant).toBe("warning");

    const restoreSummary = describeActivityEvent({
      id: "e2",
      organization_id: "o1",
      actor_user_id: "u1",
      actor_name: "Op",
      actor_email: "op@x.test",
      actor_type: "user",
      action: "revision_restored",
      entity_type: "revision",
      entity_id: "r5",
      outcome: "success",
      metadata_json: {
        job_id: "j1",
        revision_number: 5,
        restored_from_revision_number: 2,
        change_summary: "Restored from Rev #2",
      },
      created_at: "2026-12-02T10:05:00Z",
    });
    expect(restoreSummary.title).toBe("Restored Rev #2 as Rev #5");
    expect(restoreSummary.detail).toBe("Restored from Rev #2");
    expect(restoreSummary.variant).toBe("accent");
  });
});
