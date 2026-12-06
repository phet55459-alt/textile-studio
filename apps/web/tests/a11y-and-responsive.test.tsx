import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppShell } from "@/components/app-shell";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Checkbox, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { DataTable } from "@/components/ui/table";
import { Tabs } from "@/components/ui/tabs";
import { ToastProvider } from "@/components/ui/toast";
import { AuthProvider } from "@/features/auth/auth-context";
import { PlateEditorWorkspace } from "@/features/projects/plate-editor-workspace";
import type {
  ArtworkAssetItem,
  EditHistoryState,
  JobDetail,
  JobSeparationState,
  SeparationSetDetail,
} from "@/types/api";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/projects",
  useSearchParams: () => new URLSearchParams(),
}));

function makeMePayload() {
  const m1 = {
    membership_id: "m-1",
    organization_id: "org-1",
    organization_name: "Atelier Heritage Print",
    organization_slug: "atelier-heritage",
    organization_status: "active",
    role_key: "owner_admin",
    role_name: "Owner / Admin",
    status: "active",
    permissions: [
      "org:dashboard:view",
      "project:view",
      "project:create",
      "member:manage",
      "org:settings:manage",
      "audit:view",
    ],
  };
  const m2 = {
    ...m1,
    membership_id: "m-2",
    organization_id: "org-2",
    organization_name: "Second Mill",
    organization_slug: "second-mill",
  };
  return {
    user: {
      id: "u-1",
      email: "admin@heritage.test",
      full_name: "Asha Mehta",
      auth_provider: "local",
      is_active: true,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    },
    active_organization_id: "org-1",
    active_organization: m1,
    memberships: [m1, m2],
    allow_self_registration: true,
  };
}

function makeAsset(): ArtworkAssetItem {
  return {
    id: "asset-a11y-1",
    organization_id: "org-1",
    job_id: "job-1",
    asset_type: "source_original",
    original_filename: "paisley_repeat.png",
    mime_type: "image/png",
    file_size_bytes: 12000,
    width: 120,
    height: 90,
    pixel_count: 10800,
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
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  };
}

function makeJob(): JobDetail {
  const asset = makeAsset();
  return {
    id: "job-1",
    organization_id: "org-1",
    project_id: "proj-1",
    project_name: "A11y QA Project",
    project_status: "active",
    name: "Paisley Separation Job",
    customer_reference: "QA-101",
    workflow_type: "colour_layers",
    status: "processing",
    notes: null,
    source_asset_id: asset.id,
    current_revision_id: "rev-1",
    created_by_id: "u-1",
    assigned_to_id: null,
    created_by: { id: "u-1", full_name: "Asha Mehta", email: "admin@heritage.test" },
    assigned_to: null,
    asset_count: 1,
    allowed_next_statuses: ["needs_review"],
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    source_asset: asset,
    assets: [asset],
    preserved_source_assets: [],
  };
}

function makeActiveSet(): SeparationSetDetail {
  return {
    id: "set-1",
    organization_id: "org-1",
    job_id: "job-1",
    revision_id: "rev-1",
    revision_number: 1,
    revision_status: "draft",
    palette_id: "pal-1",
    processing_run_id: "run-1",
    composite_preview_asset_id: "comp-1",
    canvas_width: 120,
    canvas_height: 90,
    origin_x: 0,
    origin_y: 0,
    mask_representation: "binary",
    algorithm_name: "deterministic_pixel_separation",
    algorithm_version: "1.0.0",
    settings_json: { matching_rule: "nearest_cielab" },
    plate_count: 1,
    visible_plate_count: 1,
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
        separation_set_id: "set-1",
        palette_entry_id: "pe-1",
        mask_asset_id: "mask-1",
        name: "Indigo Core",
        colour_hex: "#18366F",
        rgb_r: 24,
        rgb_g: 54,
        rgb_b: 111,
        canvas_width: 120,
        canvas_height: 90,
        origin_x: 0,
        origin_y: 0,
        is_visible: true,
        sort_order: 0,
        swatch_metadata_json: { pixel_count: 6400, coverage_percent: 59.3 },
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
    ],
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  };
}

function makeSepState(activeSet: SeparationSetDetail): JobSeparationState {
  return {
    job_id: "job-1",
    source_asset: makeAsset(),
    confirmed_palette_id: "pal-1",
    latest_run: null,
    recent_runs: [],
    active_separation_set: activeSet,
    separation_sets: [activeSet],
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

function DialogFocusHarness() {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <Button type="button" size="sm" onClick={() => setOpen(true)}>
        Open Modal Trigger
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Revision Confirmation"
        description="Review separation edits cleanly before committing."
      >
        <Input label="Revision summary" placeholder="Enter summary note" />
      </Dialog>
    </div>
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Phase 14 Accessibility, Keyboard Navigation, and Responsive Hardening", () => {
  it("enforces modal ARIA attributes and restores trigger focus when Dialog closes", async () => {
    render(<DialogFocusHarness />);

    const trigger = screen.getByRole("button", { name: "Open Modal Trigger" });
    expect(trigger.className).toContain("min-h-[44px]");

    trigger.focus();
    expect(document.activeElement).toBe(trigger);

    fireEvent.click(trigger);

    const dialog = await screen.findByRole("dialog", { name: "Revision Confirmation" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAttribute("aria-labelledby");
    expect(dialog).toHaveAttribute("aria-describedby");
    expect(screen.getByLabelText("Revision summary")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
    await waitFor(() => {
      expect(document.activeElement).toBe(trigger);
    });
  });

  it("restores focus on mobile navigation drawer close and keeps 44px touch targets in AppShell", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(makeMePayload()), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );

    render(
      <AuthProvider>
        <ToastProvider>
          <AppShell>
            <div data-testid="shell-body">Workspace Body</div>
          </AppShell>
        </ToastProvider>
      </AuthProvider>
    );

    const openDrawerBtn = await screen.findByRole("button", { name: "Open navigation menu" });
    expect(openDrawerBtn.className).toContain("min-h-[44px]");

    const collapseBtn = screen.getByRole("button", { name: "Collapse sidebar" });
    expect(collapseBtn).toHaveAttribute("aria-expanded", "true");
    expect(collapseBtn.className).toContain("min-h-[44px]");

    const workspaceSelect = screen.getByLabelText("Active workspace");
    expect(workspaceSelect.className).toContain("min-h-[44px]");

    openDrawerBtn.focus();
    fireEvent.click(openDrawerBtn);

    const drawer = await screen.findByRole("dialog", { name: "Navigation drawer" });
    expect(drawer).toHaveAttribute("aria-modal", "true");

    const closeDrawerBtn = screen.getByRole("button", { name: "Close navigation menu" });
    fireEvent.click(closeDrawerBtn);
    await waitFor(() => {
      expect(document.activeElement).toBe(openDrawerBtn);
    });
  });

  it("validates labelled forms, error roles, responsive scrollable tables, and accessible tabs", () => {
    render(
      <div className="space-y-4">
        <Input label="Project Title" error="Project title is required." />
        <Select
          label="Matching Rule"
          options={[
            { value: "exact_rgb", label: "Exact RGB" },
            { value: "nearest_cielab", label: "Nearest CIELAB" },
          ]}
        />
        <Checkbox label="Acknowledge warnings" description="Export with warning status." />
        <Button size="icon" aria-label="Inspector info">
          i
        </Button>
        <DataTable
          caption="Audit Events"
          hideCaption={false}
          columns={[
            {
              key: "actor",
              header: "Actor",
              render: (r: { id: string; actor: string }) => r.actor,
            },
          ]}
          rows={[{ id: "row-1", actor: "admin@heritage.test" }]}
          getRowKey={(r) => r.id}
        />
        <Tabs
          label="Workspace Views"
          items={[
            { id: "overview", label: "Overview", content: <p>Overview content</p> },
            { id: "plates", label: "Plates", content: <p>Plates content</p> },
          ]}
        />
      </div>
    );

    const titleInput = screen.getByLabelText("Project Title");
    expect(titleInput).toHaveAttribute("aria-invalid", "true");
    expect(titleInput.className).toContain("min-h-[44px]");
    expect(screen.getByRole("alert")).toHaveTextContent("Project title is required.");

    const selectCtrl = screen.getByLabelText("Matching Rule");
    expect(selectCtrl.className).toContain("min-h-[44px]");

    const iconBtn = screen.getByRole("button", { name: "Inspector info" });
    expect(iconBtn.className).toContain("min-h-[44px]");
    expect(iconBtn.className).toContain("min-w-[44px]");

    const tableRegion = screen.getByRole("region", { name: "Audit Events" });
    expect(tableRegion).toHaveAttribute("tabindex", "0");
    expect(tableRegion.className).toContain("ts-table-region");

    const platesTab = screen.getByRole("tab", { name: "Plates" });
    fireEvent.click(platesTab);
    expect(platesTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Plates content")).toBeInTheDocument();
  });

  it("provides screen-reader canvas guidance, hides decorative canvas, and supports keyboard pan in PlateEditorWorkspace", async () => {
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      writable: true,
      value: () => "blob:mock-canvas",
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      writable: true,
      value: () => {},
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(() => null);

    const activeSet = makeActiveSet();
    const emptyHistory: EditHistoryState = {
      separation_set: activeSet,
      operations: [],
      can_undo: false,
      can_redo: false,
      has_unsaved_edits: false,
      unsaved_edit_count: 0,
      active_sequence_number: 0,
      is_working_draft: false,
      is_baseline: true,
      baseline_revision_id: null,
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/edit-history")) {
        return new Response(JSON.stringify(emptyHistory), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(new Blob(["png"], { type: "image/png" }), { status: 200 });
    });

    const { container } = render(
      <ToastProvider>
        <PlateEditorWorkspace
          organizationId="org-1"
          job={makeJob()}
          sepState={makeSepState(activeSet)}
          activeSet={activeSet}
          canEditPlates={true}
          onActiveSetUpdated={vi.fn()}
          onSelectRevisionSet={vi.fn().mockResolvedValue(undefined)}
          onSeparationStateReplaced={vi.fn()}
        />
      </ToastProvider>
    );

    const canvasRegion = await screen.findByRole("region", {
      name: "Interactive plate inspection and editing canvas",
    });
    expect(canvasRegion).toHaveAttribute("tabindex", "0");
    const descId = canvasRegion.getAttribute("aria-describedby");
    expect(descId).toBeTruthy();
    const helper = descId ? document.getElementById(descId) : null;
    expect(helper).not.toBeNull();
    expect(helper?.textContent).toContain("120 by 90 pixel canvas");
    expect(helper?.textContent).toContain("Use arrow keys to pan");

    const strokeCanvas = container.querySelector("canvas");
    expect(strokeCanvas).not.toBeNull();
    expect(strokeCanvas).toHaveAttribute("aria-hidden", "true");

    // Keyboard pan changes stage transform cleanly without throwing
    const stageEl = canvasRegion.firstElementChild as HTMLElement;
    const beforeTransform = stageEl.style.transform;
    canvasRegion.focus();
    fireEvent.keyDown(canvasRegion, { key: "ArrowRight" });
    await waitFor(() => {
      expect(stageEl.style.transform).not.toBe(beforeTransform);
    });
  });
});
