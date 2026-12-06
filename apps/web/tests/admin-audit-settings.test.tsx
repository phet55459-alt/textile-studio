import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AuditSettingsPage from "@/app/settings/audit/page";
import MembersSettingsPage from "@/app/settings/members/page";
import OrganizationSettingsPage from "@/app/settings/organization/page";
import { ToastProvider } from "@/components/ui/toast";
import { AuthProvider } from "@/features/auth/auth-context";
import type { AuditEventItem, OrganizationDetail, PermissionCode } from "@/types/api";

const mockReplace = vi.fn();
const mockPush = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace, push: mockPush }),
  usePathname: () => "/settings/audit",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

function makeMe(permissions: PermissionCode[], roleName = "Owner / Admin") {
  return {
    user: {
      id: "u-owner",
      email: "owner@textile.test",
      full_name: "Priya Owner",
      auth_provider: "local",
      is_active: true,
      created_at: "2026-12-01T09:00:00Z",
      updated_at: "2026-12-01T09:00:00Z",
    },
    active_organization_id: "org-1",
    active_organization: {
      membership_id: "m-owner",
      organization_id: "org-1",
      organization_name: "Surat Print Studio",
      organization_slug: "surat-print-studio",
      organization_status: "active",
      role_key: roleName === "Viewer" ? "viewer" : "owner_admin",
      role_name: roleName,
      status: "active",
      permissions,
    },
    memberships: [],
    allow_self_registration: true,
  };
}

function makeAuditEvent(idx: number, overrides: Partial<AuditEventItem> = {}): AuditEventItem {
  return {
    id: `ev-${idx}`,
    organization_id: "org-1",
    actor_user_id: "u-owner",
    actor_name: "Priya Owner",
    actor_email: "owner@textile.test",
    actor_type: "user",
    action: idx % 2 === 0 ? "settings_changed" : "security_event",
    entity_type: idx % 2 === 0 ? "organization" : "auth_session",
    entity_id: `11111111-1111-1111-1111-1111111111${String(idx).padStart(2, "0")}`,
    outcome: idx === 1 ? "failure" : "success",
    request_id: `req-${idx}`,
    metadata_json: { event: `event_${idx}`, storage_key: "[REDACTED]" },
    created_at: "2026-12-02T12:00:00Z",
    ...overrides,
  };
}

function jsonResp(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Phase 13 Organization Admin, Members & Audit Log UI", () => {
  beforeEach(() => {
    mockReplace.mockReset();
    mockPush.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("supports audit log filtering, search, pagination, and RBAC gate", async () => {
    const requestedAuditUrls: string[] = [];
    const page1Items = Array.from({ length: 20 }, (_, i) => makeAuditEvent(i + 1));
    const page2Items = [makeAuditEvent(21), makeAuditEvent(22)];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/v1/me")) {
        return jsonResp(
          makeMe([
            "org:dashboard:view",
            "org:settings:manage",
            "member:manage",
            "role:manage",
            "audit:view",
          ])
        );
      }
      if (url.includes("/api/v1/organizations/org-1/audit-logs")) {
        requestedAuditUrls.push(url);
        const parsed = new URL(url, "http://localhost");
        const page = Number(parsed.searchParams.get("page") ?? "1");
        const outcome = parsed.searchParams.get("outcome") ?? "";
        const q = parsed.searchParams.get("q") ?? "";
        if (outcome === "failure" || q === "login_failed") {
          return jsonResp({
            items: [
              makeAuditEvent(1, {
                action: "security_event",
                outcome: "failure",
                metadata_json: { event: "login_failed", client_ip: "127.0.0.1" },
              }),
            ],
            total: 1,
            page: 1,
            page_size: 20,
            total_pages: 1,
            available_actions: ["security_event", "settings_changed"],
            available_entity_types: ["auth_session", "organization"],
          });
        }
        return jsonResp({
          items: page === 2 ? page2Items : page1Items,
          total: 22,
          page,
          page_size: 20,
          total_pages: 2,
          available_actions: ["security_event", "settings_changed"],
          available_entity_types: ["auth_session", "organization"],
        });
      }
      return jsonResp({ error: { code: "NOT_FOUND", message: "Not found" } }, 404);
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <AuditSettingsPage />
        </AuthProvider>
      </ToastProvider>
    );

    expect(await screen.findByText("22 events")).toBeInTheDocument();
    expect(screen.getAllByText(/storage_key: \[REDACTED\]/).length).toBeGreaterThan(0);

    // Navigate to page 2
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(requestedAuditUrls.some((u) => u.includes("page=2"))).toBe(true);
    });

    // Apply outcome & search filters
    fireEvent.change(screen.getByLabelText("Outcome"), { target: { value: "failure" } });
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "login_failed" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    expect(await screen.findByText("1 event")).toBeInTheDocument();
    expect(screen.getByText(/event: login_failed/)).toBeInTheDocument();
    expect(
      requestedAuditUrls.some((u) => u.includes("outcome=failure") && u.includes("q=login_failed"))
    ).toBe(true);

    // Reset clears filters
    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(await screen.findByText("22 events")).toBeInTheDocument();
  });

  it("manages workspace settings cleanly without displaying unimplemented AI training toggle", async () => {
    let savedBody: Record<string, unknown> | null = null;
    const initialOrg: OrganizationDetail = {
      id: "org-1",
      name: "Surat Print Studio",
      slug: "surat-print-studio",
      status: "active",
      settings_json: {
        allow_self_approval: false,
        ai_training_opt_in: false,
        default_timezone: "UTC",
        workspace_notes: "",
      },
      created_at: "2026-12-01T09:00:00Z",
      updated_at: "2026-12-01T09:00:00Z",
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/v1/me")) {
        return jsonResp(makeMe(["org:settings:manage", "org:dashboard:view"]));
      }
      if (url.endsWith("/api/v1/organizations/org-1/settings") && method === "GET") {
        return jsonResp(initialOrg);
      }
      if (url.endsWith("/api/v1/organizations/org-1/settings") && method === "PATCH") {
        savedBody = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        return jsonResp({
          ...initialOrg,
          name: "Surat Silk Works",
          settings_json: savedBody.settings_json,
        });
      }
      return jsonResp({ error: { code: "NOT_FOUND", message: "Not found" } }, 404);
    });

    render(
      <ToastProvider>
        <AuthProvider>
          <OrganizationSettingsPage />
        </AuthProvider>
      </ToastProvider>
    );

    const nameInput = await screen.findByLabelText(/Workspace name/i);
    // FR-ORG-008: AI training toggle must never appear when training is unimplemented
    expect(screen.queryByLabelText(/AI.*training/i)).not.toBeInTheDocument();

    fireEvent.change(nameInput, { target: { value: "Surat Silk Works" } });
    fireEvent.change(screen.getByLabelText("Default workspace timezone"), {
      target: { value: "Asia/Kolkata" },
    });
    fireEvent.change(screen.getByLabelText("Workspace studio notes (optional)"), {
      target: { value: "Morning shift lead: Priya" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    const savedMsgs = await screen.findAllByText("Organization settings saved.");
    expect(savedMsgs.length).toBeGreaterThan(0);
    expect(savedBody).toEqual({
      name: "Surat Silk Works",
      settings_json: {
        allow_self_approval: false,
        ai_training_opt_in: false,
        default_timezone: "Asia/Kolkata",
        workspace_notes: "Morning shift lead: Priya",
      },
    });
  });

  it("enforces self-protection in Members UI, updates roles, invites, and blocks Viewer", async () => {
    let rolePatchPayload: unknown = null;
    let invitePayload: unknown = null;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/v1/me")) {
        return jsonResp(makeMe(["member:manage", "role:manage", "org:dashboard:view"]));
      }
      if (url.endsWith("/api/v1/organizations/org-1/members") && method === "GET") {
        return jsonResp([
          {
            membership_id: "m-owner",
            user_id: "u-owner",
            email: "owner@textile.test",
            full_name: "Priya Owner",
            role_key: "owner_admin",
            role_name: "Owner / Admin",
            status: "active",
            created_at: "2026-12-01T09:00:00Z",
          },
          {
            membership_id: "m-2",
            user_id: "u-2",
            email: "prepress@textile.test",
            full_name: "Rohan Prepress",
            role_key: "prepress_operator",
            role_name: "Prepress Operator",
            status: "active",
            created_at: "2026-12-01T10:00:00Z",
          },
        ]);
      }
      if (url.endsWith("/api/v1/organizations/org-1/invitations") && method === "GET") {
        return jsonResp([]);
      }
      if (url.endsWith("/api/v1/organizations/org-1/invitations") && method === "POST") {
        invitePayload = JSON.parse(String(init?.body ?? "{}"));
        return jsonResp(
          {
            invitation: {
              id: "inv-1",
              organization_id: "org-1",
              email: "designer@textile.test",
              role_key: "designer",
              role_name: "Designer",
              status: "pending",
              expires_at: "2026-12-05T10:00:00Z",
              created_at: "2026-12-02T10:00:00Z",
            },
            delivery_channel: "dev_outbox",
            dev_accept_token: "tok-123",
          },
          201
        );
      }
      if (url.endsWith("/api/v1/organizations/org-1/members/m-2") && method === "PATCH") {
        rolePatchPayload = JSON.parse(String(init?.body ?? "{}"));
        return jsonResp({
          membership_id: "m-2",
          user_id: "u-2",
          email: "prepress@textile.test",
          full_name: "Rohan Prepress",
          role_key: "designer",
          role_name: "Designer",
          status: "active",
          created_at: "2026-12-01T10:00:00Z",
        });
      }
      return jsonResp({ error: { code: "NOT_FOUND", message: "Not found" } }, 404);
    });

    const { unmount } = render(
      <ToastProvider>
        <AuthProvider>
          <MembersSettingsPage />
        </AuthProvider>
      </ToastProvider>
    );

    expect(await screen.findByText("Priya Owner")).toBeInTheDocument();
    // Self controls disabled cleanly
    expect(screen.getByLabelText("Role for owner@textile.test")).toBeDisabled();
    const removeButtons = screen.getAllByRole("button", { name: "Remove" });
    expect(removeButtons[0]).toBeDisabled();

    // Update other member's role
    fireEvent.change(screen.getByLabelText("Role for prepress@textile.test"), {
      target: { value: "designer" },
    });
    await waitFor(() => {
      expect(rolePatchPayload).toEqual({ role_key: "designer" });
    });

    // Send invitation
    fireEvent.change(screen.getByLabelText(/Email address/i), {
      target: { value: "designer@textile.test" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    await waitFor(() => {
      expect(invitePayload).toEqual({ email: "designer@textile.test", role_key: "designer" });
    });

    unmount();

    // Viewer lacks member:manage -> blocked by ProtectedGate
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResp(makeMe(["artwork:view"], "Viewer"))
    );
    render(
      <ToastProvider>
        <AuthProvider>
          <MembersSettingsPage />
        </AuthProvider>
      </ToastProvider>
    );
    expect(await screen.findByText(/permission/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send invitation" })).not.toBeInTheDocument();
  });
});
