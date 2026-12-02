import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import DashboardPage from "@/app/dashboard/page";
import JobDetailPage from "@/app/jobs/[jobId]/page";
import ProjectDetailPage from "@/app/projects/[projectId]/page";
import ProjectsPage from "@/app/projects/page";
import { ToastProvider } from "@/components/ui/toast";
import { AuthProvider } from "@/features/auth/auth-context";
import type { PermissionCode } from "@/types/api";

const mockReplace = vi.fn();
const mockPush = vi.fn();
let mockParams: Record<string, string> = {};

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace, push: mockPush }),
  usePathname: () => "/projects",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => mockParams,
}));

function makeMe(permissions: PermissionCode[], roleName = "Designer") {
  return {
    user: {
      id: "u-1",
      email: "designer@textile.test",
      full_name: "Asha Mehta",
      auth_provider: "supabase",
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
      role_key:
        roleName === "Viewer"
          ? "viewer"
          : roleName === "Reviewer / Approver"
            ? "reviewer_approver"
            : "owner_admin",
      role_name: roleName,
      status: "active",
      permissions,
    },
    memberships: [],
    allow_self_registration: true,
  };
}

const SAMPLE_PROJECT = {
  id: "proj-1",
  organization_id: "org-1",
  name: "Spring Resort Silk Collection",
  customer_reference: "SR-2026",
  description: "8-colour rotary scarf prints",
  status: "active",
  created_by_id: "u-1",
  created_by: { id: "u-1", full_name: "Asha Mehta", email: "designer@textile.test" },
  job_count: 1,
  active_job_count: 1,
  needs_review_count: 1,
  approved_or_exported_count: 0,
  last_job_activity_at: "2026-11-28T10:00:00Z",
  created_at: "2026-11-28T09:30:00Z",
  updated_at: "2026-11-28T10:00:00Z",
};

const SAMPLE_JOB = {
  id: "job-1",
  organization_id: "org-1",
  project_id: "proj-1",
  project_name: "Spring Resort Silk Collection",
  project_status: "active",
  name: "Emerald Paisley Scarf 90x90",
  customer_reference: "JOB-901",
  workflow_type: "colour_layers",
  status: "needs_review",
  notes: "Inspect teal highlight layer.",
  source_asset_id: null,
  current_revision_id: "rev-1",
  created_by_id: "u-1",
  assigned_to_id: "u-2",
  created_by: { id: "u-1", full_name: "Asha Mehta", email: "designer@textile.test" },
  assigned_to: { id: "u-2", full_name: "Rohan Patel", email: "operator@textile.test" },
  asset_count: 0,
  allowed_next_statuses: ["approved", "draft"],
  created_at: "2026-11-28T09:45:00Z",
  updated_at: "2026-11-28T10:00:00Z",
  source_asset: null,
  assets: [],
  preserved_source_assets: [],
};

const SAMPLE_ACTIVITY = [
  {
    id: "act-1",
    organization_id: "org-1",
    actor_user_id: "u-1",
    actor_name: "Asha Mehta",
    actor_email: "designer@textile.test",
    actor_type: "user",
    action: "job_created",
    entity_type: "job",
    entity_id: "job-1",
    outcome: "success",
    metadata_json: {
      project_id: "proj-1",
      project_name: "Spring Resort Silk Collection",
      job_name: "Emerald Paisley Scarf 90x90",
    },
    created_at: "2026-11-28T09:45:00Z",
  },
];

describe("Phase 5 Projects, Jobs, Dashboard, and Activity", () => {
  beforeEach(() => {
    mockReplace.mockReset();
    mockPush.mockReset();
    mockParams = {};
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders dashboard real counts, awaiting review queue, activity tab, and retry on error", async () => {
    let failDashboardOnce = true;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/me")) {
        return new Response(
          JSON.stringify(
            makeMe(["org:dashboard:view", "project:view", "project:create", "project:update"])
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/v1/organizations/org-1/dashboard")) {
        if (failDashboardOnce) {
          failDashboardOnce = false;
          return new Response(
            JSON.stringify({
              error: { code: "SERVER_ERROR", message: "Database temporary timeout" },
            }),
            { status: 500, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(
          JSON.stringify({
            counts: {
              total_projects: 1,
              active_projects: 1,
              archived_projects: 0,
              total_jobs: 1,
              jobs_by_status: {
                draft: 0,
                processing: 0,
                needs_review: 1,
                approved: 0,
                exported: 0,
                archived: 0,
              },
            },
            recent_projects: [SAMPLE_PROJECT],
            recent_jobs: [SAMPLE_JOB],
            awaiting_review_jobs: [SAMPLE_JOB],
            recent_activity: SAMPLE_ACTIVITY,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <DashboardPage />
        </AuthProvider>
      </ToastProvider>
    );

    expect(await screen.findByText("Database temporary timeout")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Recent Production Jobs")).toBeInTheDocument();
    expect(screen.getAllByText("Emerald Paisley Scarf 90x90").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Awaiting Review")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Recent Activity/ }));
    expect(await screen.findByText("Workspace Activity Log")).toBeInTheDocument();
    expect(screen.getByText(/By Asha Mehta/)).toBeInTheDocument();
  });

  it("supports project search/filter/create/delete confirmation and hides mutating actions from Viewer", async () => {
    const requestedUrls: string[] = [];

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      requestedUrls.push(`${method} ${url}`);

      if (url.endsWith("/api/v1/me")) {
        return new Response(
          JSON.stringify(
            makeMe(
              [
                "org:dashboard:view",
                "project:view",
                "project:create",
                "project:update",
                "org:settings:manage",
              ],
              "Owner / Admin"
            )
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/api/v1/organizations/org-1/projects") && method === "GET") {
        return new Response(
          JSON.stringify({
            items: [SAMPLE_PROJECT],
            total: 1,
            page: 1,
            page_size: 10,
            total_pages: 1,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/v1/organizations/org-1/projects") && method === "POST") {
        return new Response(
          JSON.stringify({ ...SAMPLE_PROJECT, id: "proj-2", name: "Winter Brocade" }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/v1/organizations/org-1/projects/proj-1") && method === "DELETE") {
        return new Response(JSON.stringify({ status: "deleted" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    const { unmount } = render(
      <ToastProvider>
        <AuthProvider>
          <ProjectsPage />
        </AuthProvider>
      </ToastProvider>
    );

    expect(await screen.findByText("Spring Resort Silk Collection")).toBeInTheDocument();

    // Filter projects form submission
    fireEvent.change(screen.getByLabelText("Search projects"), {
      target: { value: "scarf" },
    });
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "active" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes("q=scarf") && u.includes("status=active"))).toBe(
        true
      );
    });

    // Create project modal validates blank input then posts cleanly
    fireEvent.click(screen.getByRole("button", { name: "New project" }));
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByText("Enter a project name.")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Project name/), {
      target: { value: "Winter Brocade" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));

    await waitFor(() => {
      expect(
        requestedUrls.some(
          (u) => u.startsWith("POST ") && u.endsWith("/api/v1/organizations/org-1/projects")
        )
      ).toBe(true);
    });

    // Delete project requires confirmation
    fireEvent.click(screen.getByRole("button", { name: "Delete Spring Resort Silk Collection" }));
    expect(await screen.findByText("Permanently delete project?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete permanently" }));

    await waitFor(() => {
      expect(
        requestedUrls.some(
          (u) =>
            u.startsWith("DELETE ") && u.endsWith("/api/v1/organizations/org-1/projects/proj-1")
        )
      ).toBe(true);
    });

    unmount();
    fetchSpy.mockReset();

    // Viewer cannot see Create / Edit / Archive / Delete buttons
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/me")) {
        return new Response(
          JSON.stringify(makeMe(["org:dashboard:view", "project:view"], "Viewer")),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/api/v1/organizations/org-1/projects")) {
        return new Response(
          JSON.stringify({
            items: [SAMPLE_PROJECT],
            total: 1,
            page: 1,
            page_size: 10,
            total_pages: 1,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <ProjectsPage />
        </AuthProvider>
      </ToastProvider>
    );

    expect(await screen.findByText("Spring Resort Silk Collection")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New project" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Delete/ })).not.toBeInTheDocument();
  });

  it("loads project detail and executes job creation modal inside project", async () => {
    mockParams = { projectId: "proj-1" };
    const requests: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      requests.push(`${method} ${url}`);

      if (url.endsWith("/api/v1/me")) {
        return new Response(
          JSON.stringify(
            makeMe(["org:dashboard:view", "project:view", "project:create", "project:update"])
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/api/v1/organizations/org-1/projects/proj-1/activity")) {
        return new Response(JSON.stringify(SAMPLE_ACTIVITY), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/api/v1/organizations/org-1/projects/proj-1")) {
        return new Response(JSON.stringify({ ...SAMPLE_PROJECT, jobs: [SAMPLE_JOB] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/api/v1/organizations/org-1/assignees")) {
        return new Response(
          JSON.stringify([
            {
              user_id: "u-2",
              full_name: "Rohan Patel",
              email: "operator@textile.test",
              role_key: "prepress_operator",
              role_name: "Prepress Operator",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/v1/organizations/org-1/projects/proj-1/jobs") && method === "POST") {
        return new Response(
          JSON.stringify({ ...SAMPLE_JOB, id: "job-2", name: "Ochre Repeat Print" }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <ProjectDetailPage />
        </AuthProvider>
      </ToastProvider>
    );

    expect(
      await screen.findByRole("heading", { name: "Spring Resort Silk Collection" })
    ).toBeInTheDocument();
    expect(screen.getByText("Emerald Paisley Scarf 90x90")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "New job" }));
    expect(await screen.findByText("New production job")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Job name/), {
      target: { value: "Ochre Repeat Print" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create job" }));

    await waitFor(() => {
      expect(
        requests.some(
          (u) =>
            u.startsWith("POST ") && u.endsWith("/api/v1/organizations/org-1/projects/proj-1/jobs")
        )
      ).toBe(true);
    });
    expect(mockPush).toHaveBeenCalledWith("/jobs/job-2");
  });

  it("loads job detail, transitions status with note, and keeps linked assets empty state clean", async () => {
    mockParams = { jobId: "job-1" };
    let currentStatus = "needs_review";

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (url.endsWith("/api/v1/artwork/config")) {
        return new Response(
          JSON.stringify({
            allowed_formats: ["png", "jpeg"],
            allowed_extensions: [".png", ".jpg", ".jpeg"],
            max_upload_size_mb: 50,
            max_upload_size_bytes: 52428800,
            max_image_pixels: 100000000,
            max_image_dimension_px: 20000,
            thumbnail_max_size_px: 640,
            limits_provisional: true,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/v1/me")) {
        return new Response(
          JSON.stringify(
            makeMe(
              ["org:dashboard:view", "project:view", "artwork:view", "review:decide"],
              "Reviewer / Approver"
            )
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/api/v1/organizations/org-1/jobs/job-1/activity")) {
        return new Response(JSON.stringify(SAMPLE_ACTIVITY), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/api/v1/organizations/org-1/jobs/job-1") && method === "GET") {
        return new Response(
          JSON.stringify({
            ...SAMPLE_JOB,
            status: currentStatus,
            allowed_next_statuses: currentStatus === "needs_review" ? ["approved", "draft"] : [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/v1/organizations/org-1/jobs/job-1") && method === "PATCH") {
        currentStatus = "approved";
        return new Response(
          JSON.stringify({
            ...SAMPLE_JOB,
            status: "approved",
            allowed_next_statuses: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <JobDetailPage />
        </AuthProvider>
      </ToastProvider>
    );

    expect(
      await screen.findByRole("heading", { name: "Emerald Paisley Scarf 90x90" })
    ).toBeInTheDocument();
    expect(screen.getByText("No source artwork attached")).toBeInTheDocument();
    expect(screen.getByText("Rohan Patel")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Transition note (optional)"), {
      target: { value: "Colour seam approved" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Approve Job" }));

    await waitFor(() => {
      expect(screen.getByText("Current: Approved")).toBeInTheDocument();
    });
  });
});
