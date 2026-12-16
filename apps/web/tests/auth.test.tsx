import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppShell } from "@/components/app-shell";
import { ProtectedGate } from "@/components/protected-gate";
import { AuthProvider } from "@/features/auth/auth-context";
import LoginPage from "@/app/login/page";
import RegisterPage from "@/app/register/page";
import {
  clearRecordedSessionExpiry,
  recordSessionExpiresAt,
  selectOrganization,
} from "@/services/api-client";

const mockReplace = vi.fn();
const mockPush = vi.fn();
let mockPathname = "/dashboard";
let mockSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace, push: mockPush }),
  usePathname: () => mockPathname,
  useSearchParams: () => mockSearchParams,
}));

function makeMeResponse(options?: {
  roleKey?: "owner_admin" | "viewer";
  withMemberships?: boolean;
}) {
  const roleKey = options?.roleKey ?? "owner_admin";
  const withMemberships = options?.withMemberships ?? true;
  const permissions =
    roleKey === "owner_admin"
      ? [
          "org:dashboard:view",
          "project:view",
          "project:create",
          "member:manage",
          "org:settings:manage",
          "audit:view",
        ]
      : ["org:dashboard:view", "project:view", "artwork:view", "export:download"];

  const membership = {
    membership_id: "m-1",
    organization_id: "org-1",
    organization_name: "Atelier One",
    organization_slug: "atelier-one",
    organization_status: "active",
    role_key: roleKey,
    role_name: roleKey === "owner_admin" ? "Owner / Admin" : "Viewer",
    status: "active",
    permissions,
  };

  return {
    user: {
      id: "u-1",
      email: "user@atelier.test",
      full_name: "Atelier User",
      auth_provider: "supabase",
      is_active: true,
      created_at: "2026-11-27T00:00:00Z",
      updated_at: "2026-11-27T00:00:00Z",
    },
    active_organization_id: withMemberships ? "org-1" : null,
    active_organization: withMemberships ? membership : null,
    memberships: withMemberships ? [membership] : [],
    allow_self_registration: true,
  };
}

describe("Phase 3 auth, protected routes, CSRF, and permission-aware UI tests", () => {
  beforeEach(() => {
    mockReplace.mockReset();
    mockPush.mockReset();
    mockPathname = "/dashboard";
    mockSearchParams = new URLSearchParams();
    clearRecordedSessionExpiry();
    document.cookie = "ts_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("redirects unauthenticated user with expired session notice to /login", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        return Promise.resolve(new Response(null, { status: 401 }));
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({
            error: { code: "SESSION_EXPIRED", message: "Your session has expired." },
          }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        )
      );
    });

    render(
      <AuthProvider>
        <ProtectedGate requiredPermission="org:dashboard:view">
          <div>Protected Dashboard Content</div>
        </ProtectedGate>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith("/login?reason=expired&next=%2Fdashboard");
    });
    expect(screen.queryByText("Protected Dashboard Content")).not.toBeInTheDocument();
  });

  it("displays no-workspace state when authenticated user has zero memberships", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(makeMeResponse({ withMemberships: false })), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );

    render(
      <AuthProvider>
        <ProtectedGate requiredPermission="org:dashboard:view">
          <div>Protected Dashboard Content</div>
        </ProtectedGate>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "No workspace assigned" })).toBeInTheDocument();
    });
    expect(screen.queryByText("Protected Dashboard Content")).not.toBeInTheDocument();
  });

  it("hides admin nav and renders 403 Unauthorized screen for Viewer role", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(makeMeResponse({ roleKey: "viewer" })), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );

    render(
      <AuthProvider>
        <AppShell>
          <ProtectedGate requiredPermission="member:manage">
            <div>Admin Members Table</div>
          </ProtectedGate>
        </AppShell>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(
        screen.getByRole("heading", {
          name: "You don't have permission to perform this action.",
        })
      ).toBeInTheDocument();
    });
    expect(screen.queryByRole("link", { name: "Settings" })).not.toBeInTheDocument();
    expect(screen.queryByText("Admin Members Table")).not.toBeInTheDocument();
  });

  it("shows Settings nav for Owner/Admin and includes X-CSRF-Token on mutations", async () => {
    document.cookie = "ts_csrf=csrf-token-xyz; path=/";
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/organizations/select")) {
        return Promise.resolve(
          new Response(JSON.stringify(makeMeResponse({ roleKey: "owner_admin" })), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify(makeMeResponse({ roleKey: "owner_admin" })), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    });

    render(
      <AuthProvider>
        <AppShell>
          <div>Shell Ready</div>
        </AppShell>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole("link", { name: "Settings" })).toBeInTheDocument();
    });

    await selectOrganization("org-1");
    const selectCall = fetchSpy.mock.calls.find((call) =>
      String(call[0]).endsWith("/api/v1/organizations/select")
    );
    expect(selectCall).toBeDefined();
    expect(selectCall?.[1]?.credentials).toBe("include");
    expect((selectCall?.[1]?.headers as Record<string, string>)["X-CSRF-Token"]).toBe(
      "csrf-token-xyz"
    );
  });

  it("prevents duplicate login submission and renders generic login error", async () => {
    let resolveLogin!: (val: Response) => void;
    const pendingLogin = new Promise<Response>((resolve) => {
      resolveLogin = resolve;
    });

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/me")) {
        return Promise.resolve(new Response(null, { status: 401 }));
      }
      if (url.endsWith("/api/v1/auth/config")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ auth_provider: "supabase", allow_self_registration: true }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/api/v1/auth/login")) {
        return pendingLogin;
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <AuthProvider>
        <LoginPage />
      </AuthProvider>
    );

    fireEvent.change(screen.getByLabelText("Work email"), {
      target: { value: "user@atelier.test" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "wrong-password" },
    });

    const submitButton = screen.getByRole("button", { name: "Sign in" });
    fireEvent.click(submitButton);
    fireEvent.click(submitButton);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Signing in..." })).toBeDisabled();
    });
    const loginCalls = fetchSpy.mock.calls.filter((call) =>
      String(call[0]).endsWith("/api/v1/auth/login")
    );
    expect(loginCalls).toHaveLength(1);

    resolveLogin(
      new Response(
        JSON.stringify({
          error: { code: "INVALID_CREDENTIALS", message: "Invalid email or password." },
        }),
        { status: 401, headers: { "Content-Type": "application/json" } }
      )
    );

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Invalid email or password.");
    });
  });

  it("clears state and redirects cleanly on signOut even when logout returns 401 expired", async () => {
    document.cookie = "ts_csrf=csrf-token-xyz; path=/";
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/logout")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              error: { code: "SESSION_EXPIRED", message: "Your session has expired. Sign in again." },
            }),
            { status: 401, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify(makeMeResponse({ roleKey: "owner_admin" })), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    });

    render(
      <AuthProvider>
        <AppShell>
          <div>Shell Ready</div>
        </AppShell>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("Shell Ready")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "User account menu" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Sign out/i }));

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith("/login");
    });
  });

  it("proactively refreshes expired access cookie without hitting /api/v1/me 401 when CSRF session is present", async () => {
    document.cookie = "ts_csrf=csrf-token-xyz; path=/";
    recordSessionExpiresAt(new Date(Date.now() - 60_000).toISOString());
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              authenticated: true,
              session_expires_at: new Date(Date.now() + 30 * 60_000).toISOString(),
              me: makeMeResponse({ roleKey: "owner_admin" }),
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      return Promise.resolve(new Response(null, { status: 401 }));
    });

    render(
      <AuthProvider>
        <ProtectedGate requiredPermission="org:dashboard:view">
          <div>Protected Dashboard Content</div>
        </ProtectedGate>
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("Protected Dashboard Content")).toBeInTheDocument();
    });
    expect(fetchSpy.mock.calls.some((call) => String(call[0]).endsWith("/api/v1/me"))).toBe(false);
    expect(fetchSpy.mock.calls.some((call) => String(call[0]).endsWith("/api/v1/auth/refresh"))).toBe(
      true
    );
  });

  it("shows Resend confirmation email button on /login when EMAIL_NOT_CONFIRMED is returned", async () => {
    mockPathname = "/login";
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/config")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ auth_provider: "supabase", allow_self_registration: true }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/api/v1/auth/login")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              error: {
                code: "EMAIL_NOT_CONFIRMED",
                message: "Confirm your email address before signing in.",
              },
            }),
            { status: 401, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/api/v1/auth/resend-confirmation")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              sent: true,
              message:
                "If an unconfirmed account matches that email, a new confirmation link has been sent. Check your inbox and spam folder.",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      return Promise.resolve(new Response(null, { status: 401 }));
    });

    render(
      <AuthProvider>
        <LoginPage />
      </AuthProvider>
    );

    fireEvent.change(await screen.findByLabelText(/Work email/i), {
      target: { value: "trianox0@gmail.com" },
    });
    fireEvent.change(screen.getByLabelText(/^Password/i), {
      target: { value: "StrongPassword123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Sign in$/i }));

    expect(
      await screen.findByText(/Confirm your email address before signing in/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/Spam\/Junk/i)).toBeInTheDocument();

    const resendBtn = screen.getByRole("button", { name: /Resend confirmation email/i });
    fireEvent.click(resendBtn);

    await waitFor(() => {
      expect(
        screen.getByText(/a new confirmation link has been sent/i)
      ).toBeInTheDocument();
    });
    expect(
      fetchSpy.mock.calls.some((call) =>
        String(call[0]).endsWith("/api/v1/auth/resend-confirmation")
      )
    ).toBe(true);
  });

  it("shows resend option and Spam/Junk hint on /register after unconfirmed signup", async () => {
    mockPathname = "/register";
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/config")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ auth_provider: "supabase", allow_self_registration: true }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/api/v1/auth/register")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              authenticated: false,
              requires_email_confirmation: true,
              message: "Account created. Confirm your email address before signing in.",
              me: null,
            }),
            { status: 201, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      return Promise.resolve(new Response(null, { status: 401 }));
    });

    render(
      <AuthProvider>
        <RegisterPage />
      </AuthProvider>
    );

    fireEvent.change(await screen.findByLabelText(/Full name/i), {
      target: { value: "Nehal Jadav" },
    });
    fireEvent.change(screen.getByLabelText(/Work email/i), {
      target: { value: "nehaljadav04@gmail.com" },
    });
    fireEvent.change(screen.getByLabelText(/^Password/i), {
      target: { value: "StrongPassword123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create account/i }));

    expect(await screen.findByText(/Check your email/i)).toBeInTheDocument();
    expect(screen.getByText(/nehaljadav04@gmail.com/i)).toBeInTheDocument();
    expect(screen.getByText(/Spam\/Junk/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Resend in 60s/i })).toBeDisabled();
    expect(screen.getByRole("link", { name: /Go to sign in/i })).toHaveAttribute("href", "/login");
  });

  it("sets cooldown and shows warning on resend 429 rate limit and honest error on EMAIL_DELIVERY_REJECTED", async () => {
    mockPathname = "/login";
    let resendAttempt = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/config")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ auth_provider: "supabase", allow_self_registration: true }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/api/v1/auth/login")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              error: {
                code: "EMAIL_NOT_CONFIRMED",
                message: "Confirm your email address before signing in.",
              },
            }),
            { status: 401, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/api/v1/auth/resend-confirmation")) {
        resendAttempt += 1;
        if (resendAttempt === 1) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                error: {
                  code: "EMAIL_DELIVERY_REJECTED",
                  message:
                    "The email provider rejected this address and no email was sent. Double-check the email spelling or ask an admin to verify your account.",
                },
              }),
              { status: 400, headers: { "Content-Type": "application/json" } }
            )
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              error: {
                code: "AUTH_PROVIDER_RATE_LIMITED",
                message:
                  "The email provider temporarily rate-limited confirmation emails. Wait a minute, check your Inbox/Spam folder, or ask an admin to confirm your account.",
                details: { retry_after_seconds: 90 },
              },
            }),
            {
              status: 429,
              headers: {
                "Content-Type": "application/json",
                "Retry-After": "90",
              },
            }
          )
        );
      }
      return Promise.resolve(new Response(null, { status: 401 }));
    });

    render(
      <AuthProvider>
        <LoginPage />
      </AuthProvider>
    );

    fireEvent.change(await screen.findByLabelText(/Work email/i), {
      target: { value: "trianox0@gmail.com" },
    });
    fireEvent.change(screen.getByLabelText(/^Password/i), {
      target: { value: "StrongPassword123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Sign in$/i }));

    // 1. First click -> honest 400 EMAIL_DELIVERY_REJECTED error banner (button stays enabled)
    fireEvent.click(await screen.findByRole("button", { name: /Resend confirmation email/i }));
    expect(await screen.findByText(/no email was sent/i)).toBeInTheDocument();

    // 2. Second click -> 429 rate limit sets 90s cooldown and shows amber status notice
    fireEvent.click(screen.getByRole("button", { name: /Resend confirmation email/i }));
    expect(await screen.findByText(/temporarily rate-limited/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Resend available in 90s/i })).toBeDisabled();
  });

  it("skips /api/v1/me and /api/v1/auth/refresh on /register when logged out and handles 429 + duplicate clicks cleanly", async () => {
    mockPathname = "/register";
    let registerCalls = 0;
    let resolveRegister!: (val: Response) => void;
    const pendingRegister = new Promise<Response>((resolve) => {
      resolveRegister = resolve;
    });

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/config")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ auth_provider: "supabase", allow_self_registration: true }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/api/v1/auth/register")) {
        registerCalls += 1;
        return pendingRegister;
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <AuthProvider>
        <RegisterPage />
      </AuthProvider>
    );

    fireEvent.change(await screen.findByLabelText(/Full name/i), {
      target: { value: "Het Patel" },
    });
    fireEvent.change(screen.getByLabelText(/Work email/i), {
      target: { value: "het4578@gmail.com" },
    });
    fireEvent.change(screen.getByLabelText(/^Password/i), {
      target: { value: "StrongPassword123!" },
    });

    // No spurious /me or /refresh requests while logged out on /register
    expect(fetchSpy.mock.calls.some((call) => String(call[0]).endsWith("/api/v1/me"))).toBe(false);
    expect(
      fetchSpy.mock.calls.some((call) => String(call[0]).endsWith("/api/v1/auth/refresh"))
    ).toBe(false);

    // Double submit within same tick -> only 1 POST /api/v1/auth/register sent
    const submitBtn = screen.getByRole("button", { name: /Create account/i });
    fireEvent.click(submitBtn);
    fireEvent.click(submitBtn);
    expect(registerCalls).toBe(1);

    resolveRegister(
      new Response(
        JSON.stringify({
          error: {
            code: "AUTH_PROVIDER_RATE_LIMITED",
            message:
              "The email verification service reached its temporary sending limit. Please wait a few minutes before trying again.",
            details: { retry_after_seconds: 90 },
          },
        }),
        {
          status: 429,
          headers: { "Content-Type": "application/json", "Retry-After": "90" },
        }
      )
    );

    expect(await screen.findByText(/Email sending limit reached/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Try again in 90s/i })).toBeDisabled();
  });
});
