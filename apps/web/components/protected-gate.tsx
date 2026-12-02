"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { ErrorState, SkeletonCard } from "@/components/feedback/states";
import { Badge } from "@/components/ui/badge";
import { ButtonLink } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { ShieldIcon } from "@/components/ui/icons";
import { useAuth } from "@/features/auth/auth-context";
import type { PermissionCode } from "@/types/api";

interface ProtectedGateProps {
  children: ReactNode;
  requiredPermission?: PermissionCode;
  requireWorkspace?: boolean;
}

/** Guards protected screens against unauthenticated, no-workspace, and unauthorized access. */
export function ProtectedGate({
  children,
  requiredPermission,
  requireWorkspace = true,
}: ProtectedGateProps) {
  const router = useRouter();
  const pathname = usePathname();
  const {
    status,
    me,
    activeOrganization,
    sessionExpired,
    errorMessage,
    hasPermission,
    refreshSession,
  } = useAuth();

  useEffect(() => {
    if (status === "unauthenticated") {
      const params = new URLSearchParams();
      if (sessionExpired) {
        params.set("reason", "expired");
      }
      if (pathname && pathname.startsWith("/") && pathname !== "/login") {
        params.set("next", pathname);
      }
      const query = params.toString();
      router.replace(query ? `/login?${query}` : "/login");
    }
  }, [pathname, router, sessionExpired, status]);

  if (status === "loading") {
    return <SkeletonCard label="Verifying your workspace session..." rows={3} />;
  }

  if (status === "error") {
    return (
      <ErrorState
        title="Unable to verify session"
        message={errorMessage ?? "Could not reach the authentication service."}
        onRetry={() => void refreshSession()}
      />
    );
  }

  if (status === "unauthenticated" || me === null) {
    return <SkeletonCard label="Redirecting to sign in..." rows={2} />;
  }

  if (requireWorkspace && activeOrganization === null) {
    const hasMemberships = me.memberships.length > 0;
    return (
      <Card>
        <CardContent className="space-y-4">
          <Badge variant="warning" dot>
            Workspace selection required
          </Badge>
          <h1 className="text-xl font-semibold text-ink">
            {hasMemberships ? "Select an organization workspace" : "No workspace assigned"}
          </h1>
          <p className="max-w-2xl text-sm text-muted">
            {hasMemberships
              ? "You belong to multiple organizations. Choose an active workspace before continuing."
              : "Your account is signed in, but you do not belong to any organization workspace yet. Create a workspace or open an invitation link from your administrator."}
          </p>
          <div className="flex flex-wrap gap-2.5">
            <ButtonLink href="/workspaces/select" variant="primary">
              {hasMemberships ? "Select workspace" : "Create or join workspace"}
            </ButtonLink>
            <ButtonLink href="/accept-invitation" variant="outline">
              Accept invitation
            </ButtonLink>
          </div>
        </CardContent>
      </Card>
    );
  }

  if (requiredPermission && !hasPermission(requiredPermission)) {
    return (
      <section
        role="alert"
        className="rounded-lg border border-status-warningBorder bg-status-warningBg p-6 text-status-warningText"
      >
        <div className="flex items-center gap-2">
          <ShieldIcon className="h-4 w-4 shrink-0" />
          <p className="font-mono text-xs font-semibold uppercase tracking-wider">
            403 · Access Restricted
          </p>
        </div>
        <h1 className="mt-2 text-xl font-semibold text-ink">
          You don&apos;t have permission to perform this action.
        </h1>
        <p className="mt-1.5 text-sm text-ink-secondary">
          Your current role ({activeOrganization?.role_name ?? "Member"}) does not allow access to
          this section. Contact an organization Owner/Admin if you require elevated access.
        </p>
        <div className="mt-4">
          <ButtonLink href="/dashboard" variant="outline">
            Back to dashboard
          </ButtonLink>
        </div>
      </section>
    );
  }

  return <>{children}</>;
}
