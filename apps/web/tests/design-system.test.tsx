import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppShell } from "@/components/app-shell";
import {
  EmptyState,
  ErrorState,
  SkeletonCard,
  TruncatedFilename,
  TruncatedText,
} from "@/components/feedback/states";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DropdownMenu } from "@/components/ui/dropdown-menu";
import { HintLayer, tip } from "@/components/ui/hint-layer";
import { Checkbox, Input, PasswordInput, Textarea } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { DataTable, TablePagination } from "@/components/ui/table";
import { Tabs } from "@/components/ui/tabs";
import { ToastProvider, useToast } from "@/components/ui/toast";
import { Tooltip } from "@/components/ui/tooltip";
import { AuthProvider } from "@/features/auth/auth-context";
import ProjectsPage from "@/app/projects/page";

const mockReplace = vi.fn();
const mockPush = vi.fn();
let mockPathname = "/dashboard";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace, push: mockPush }),
  usePathname: () => mockPathname,
  useSearchParams: () => new URLSearchParams(),
}));

function makeMePayload() {
  const membership = {
    membership_id: "m-1",
    organization_id: "org-1",
    organization_name: "Chiripal Print Works Very Long Organization Title",
    organization_slug: "chiripal-print-works",
    organization_status: "active",
    role_key: "owner_admin",
    role_name: "Owner / Admin",
    status: "active",
    permissions: [
      "org:dashboard:view",
      "project:view",
      "project:create",
      "artwork:upload",
      "member:manage",
      "org:settings:manage",
      "audit:view",
    ],
  };

  return {
    user: {
      id: "u-1",
      email: "operator@chiripal.test",
      full_name: "Priya Sharma",
      auth_provider: "supabase",
      is_active: true,
      created_at: "2026-11-28T00:00:00Z",
      updated_at: "2026-11-28T00:00:00Z",
    },
    active_organization_id: "org-1",
    active_organization: membership,
    memberships: [membership],
    allow_self_registration: true,
  };
}

function ToastHarness() {
  const toast = useToast();
  return (
    <Button onClick={() => toast.success("Workspace settings updated.", "Saved")}>
      Trigger toast
    </Button>
  );
}

describe("Phase 4 application shell and reusable design system", () => {
  beforeEach(() => {
    mockReplace.mockReset();
    mockPush.mockReset();
    mockPathname = "/dashboard";
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("supports sidebar collapse/expand, mobile drawer, active nav state, and user dropdown menu", async () => {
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
            <PageHeader
              title="Production Workspace"
              description="Manage active jobs and workspace roles."
              breadcrumbs={[
                { label: "Dashboard", href: "/dashboard" },
                { label: "Production Workspace" },
              ]}
              actions={<Badge variant="accent">Prepress</Badge>}
            />
          </AppShell>
        </ToastProvider>
      </AuthProvider>
    );

    await waitFor(() => {
      const primaryNav = screen.getByRole("navigation", { name: "Primary" });
      expect(within(primaryNav).getByRole("link", { name: "Studio" })).toHaveAttribute(
        "aria-current",
        "page"
      );
    });

    // Simplified navigation: designs first, no workspace hop for single-workspace users.
    const primaryNav = screen.getByRole("navigation", { name: "Primary" });
    expect(within(primaryNav).getByRole("link", { name: "Designs" })).toHaveAttribute(
      "href",
      "/designs"
    );
    expect(within(primaryNav).queryByRole("link", { name: "Workspaces" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New design" })).toHaveAttribute("href", "/dashboard");

    // Breadcrumb marks current item accessibly
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toBeInTheDocument();
    expect(screen.getByText("Production Workspace", { selector: "span" })).toHaveAttribute(
      "aria-current",
      "page"
    );

    // Collapse and expand sidebar
    const collapseBtn = screen.getByRole("button", { name: "Collapse sidebar" });
    expect(collapseBtn).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(collapseBtn);
    expect(screen.getByRole("button", { name: "Expand sidebar" })).toHaveAttribute(
      "aria-expanded",
      "false"
    );

    // Mobile drawer opens and closes via native dialog
    const openDrawerBtn = screen.getByRole("button", { name: "Open navigation menu" });
    fireEvent.click(openDrawerBtn);
    expect(screen.getByRole("navigation", { name: "Mobile navigation" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close navigation menu" }));
    expect(screen.queryByRole("navigation", { name: "Mobile navigation" })).not.toBeInTheDocument();

    // User account dropdown menu opens, navigates with arrow keys, and closes on Escape
    const userMenuTrigger = screen.getByRole("button", { name: "User account menu" });
    fireEvent.keyDown(userMenuTrigger, { key: "ArrowDown" });
    const menu = screen.getByRole("menu");
    expect(menu).toBeInTheDocument();
    fireEvent.keyDown(menu, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("renders accessible form controls, tabs with keyboard navigation, tooltips, and truncation", () => {
    const onTabChange = vi.fn();

    render(
      <div className="space-y-4">
        <Card>
          <CardHeader title="Form Controls" />
          <CardContent className="space-y-3">
            <Input
              id="sample-input"
              label="Artwork Reference"
              hint="Alphanumeric reference code"
              error="Reference code is required."
              required
            />
            <Textarea id="sample-notes" label="Operator Notes" />
            <Checkbox id="sample-check" label="Require independent review" />
            <Select
              id="sample-select"
              label="Workflow"
              options={[
                { value: "colour_layers", label: "Colour layers" },
                { value: "spot_channels", label: "Spot channels (Planned)", disabled: true },
              ]}
            />
          </CardContent>
        </Card>

        <Tabs
          label="Workspace Inspector"
          onTabChange={onTabChange}
          items={[
            { id: "summary", label: "Summary", content: <div>Summary Panel</div> },
            { id: "history", label: "History", content: <div>History Panel</div> },
          ]}
        />

        <Tooltip content="Additional context for prepress operators">
          <Button>Inspect plates</Button>
        </Tooltip>

        <TruncatedText text="Very Long Customer Textile Design Name 2026 Collection" />
        <TruncatedFilename filename="spring_paisley_allover_repeat_final_v4.tiff" />
      </div>
    );

    const input = screen.getByLabelText(/Artwork Reference/);
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("Reference code is required.");

    const summaryTab = screen.getByRole("tab", { name: "Summary" });
    expect(summaryTab).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(summaryTab, { key: "ArrowRight" });
    expect(onTabChange).toHaveBeenCalledWith("history");
    expect(screen.getByRole("tab", { name: "History" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("History Panel")).toBeVisible();

    const inspectBtn = screen.getByRole("button", { name: "Inspect plates" });
    fireEvent.focus(inspectBtn);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("Additional context for prepress operators");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(tooltip).toHaveAttribute("aria-hidden", "true");

    expect(
      screen.getByText("Very Long Customer Textile Design Name 2026 Collection")
    ).toBeInTheDocument();
    expect(screen.getByText(/spring_paisley_allover_repeat_final_v4/)).toBeInTheDocument();
  });

  it("renders table, pagination, states, confirm dialog, and persistent toast notifications", async () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    const onRetry = vi.fn();
    const onPageChange = vi.fn();

    render(
      <ToastProvider>
        <DataTable
          caption="Jobs Index"
          hideCaption={false}
          columns={[
            {
              key: "name",
              header: "Job Name",
              render: (row: { id: string; name: string }) => row.name,
            },
          ]}
          rows={[{ id: "1", name: "Indigo_Floral_Repeat.png" }]}
          getRowKey={(r) => r.id}
        />
        <TablePagination page={1} pageSize={10} totalItems={24} onPageChange={onPageChange} />
        <SkeletonCard label="Loading preview..." rows={2} />
        <EmptyState title="No items" description="Nothing uploaded yet." />
        <ErrorState title="Request failed" message="Try again shortly." onRetry={onRetry} />
        <ConfirmDialog
          open={true}
          onCancel={onCancel}
          onConfirm={onConfirm}
          title="Discard edits?"
          description="Unsaved plate changes will be lost."
          confirmLabel="Discard"
          tone="danger"
        />
        <DropdownMenu
          triggerLabel="Actions"
          items={[{ id: "copy", label: "Copy ID", onSelect: vi.fn() }]}
        />
        <ToastHarness />
      </ToastProvider>
    );

    expect(screen.getByRole("region", { name: "Jobs Index" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("columnheader", { name: "Job Name" })).toHaveAttribute("scope", "col");
    fireEvent.click(screen.getByRole("button", { name: /Next/ }));
    expect(onPageChange).toHaveBeenCalledWith(2);

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Trigger toast" }));
    expect(screen.getByRole("region", { name: "Notifications" })).toHaveTextContent(
      "Workspace settings updated."
    );
    fireEvent.click(screen.getByRole("button", { name: "Dismiss notification" }));
    expect(screen.queryByRole("region", { name: "Notifications" })).not.toBeInTheDocument();
  });

  it("presents API-backed Projects list and enables New collection only for permitted roles", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/me")) {
        return new Response(JSON.stringify(makeMePayload()), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/api/v1/organizations/org-1/projects")) {
        return new Response(
          JSON.stringify({
            items: [],
            total: 0,
            page: 1,
            page_size: 10,
            total_pages: 0,
          }),
          {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }
        );
      }
      return new Response(JSON.stringify({}), { status: 404 });
    });

    mockPathname = "/projects";
    render(
      <AuthProvider>
        <ProjectsPage />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Collections" })).toBeInTheDocument();
    });
    expect(await screen.findByRole("button", { name: "New collection" })).toBeEnabled();
    expect(screen.getByText("No projects in this workspace yet")).toBeInTheDocument();
  });

  it("shows a hover hint with title and shortcut, links it for screen readers, and hides it", async () => {
    render(
      <>
        <HintLayer />
        <button type="button" {...tip("Zooms the canvas in", { title: "Zoom in", kbd: "+" })}>
          Zoom
        </button>
        <span>elsewhere</span>
      </>
    );
    const button = screen.getByRole("button", { name: "Zoom" });
    fireEvent.pointerOver(button, { pointerType: "mouse" });
    const hint = await screen.findByRole("tooltip");
    expect(hint).toHaveTextContent("Zoom in");
    expect(hint).toHaveTextContent("Zooms the canvas in");
    expect(within(hint).getByText("+").tagName).toBe("KBD");
    expect(button).toHaveAccessibleDescription(/Zooms the canvas in/);

    // Touch never shows hints; a press or Esc hides one that is open.
    fireEvent.pointerDown(button);
    await waitFor(() => expect(screen.queryByRole("tooltip")).not.toBeInTheDocument());
    expect(button.getAttribute("aria-describedby") ?? "").not.toContain("ts-hint");
    // jsdom's synthetic pointer events carry no pointerType, so build a touch one by hand.
    const touch = new MouseEvent("pointerover", { bubbles: true });
    Object.defineProperty(touch, "pointerType", { value: "touch" });
    button.dispatchEvent(touch);
    await new Promise((r) => setTimeout(r, 600));
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("lets a password be shown to check it before submitting", () => {
    render(<PasswordInput label="Password" value="Secret-1" onChange={() => undefined} />);
    const field = screen.getByLabelText("Password");
    expect(field).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(field).toHaveAttribute("type", "text");
    fireEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(field).toHaveAttribute("type", "password");
  });
});
