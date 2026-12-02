"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";

import { ErrorState, SkeletonCard } from "@/components/feedback/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/features/auth/auth-context";
import { ApiClientError, getAuthConfig, login } from "@/services/api-client";

function sanitizeNextPath(rawNext: string | null): string {
  if (!rawNext || !rawNext.startsWith("/") || rawNext.startsWith("//")) {
    return "/dashboard";
  }
  return rawNext;
}

function LoginFormContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { status, setAuthenticatedUser, clearExpiredNotice } = useAuth();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [allowSelfReg, setAllowSelfReg] = useState(true);

  const reason = searchParams.get("reason");
  const nextPath = sanitizeNextPath(searchParams.get("next"));

  useEffect(() => {
    void getAuthConfig()
      .then((cfg) => setAllowSelfReg(cfg.allow_self_registration))
      .catch(() => {
        // Keep safe fallback if backend config is temporarily unreachable.
      });
  }, []);

  useEffect(() => {
    if (status === "authenticated") {
      router.replace(nextPath);
    }
  }, [nextPath, router, status]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) {
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    clearExpiredNotice();

    try {
      const res = await login({ email, password });
      setAuthenticatedUser(res.me);
      if (res.me.memberships.length > 1 && !res.me.active_organization_id) {
        router.replace("/workspaces/select");
      } else {
        router.replace(nextPath);
      }
    } catch (error) {
      setErrorMsg(
        error instanceof ApiClientError
          ? error.message
          : "Sign-in failed. Check your credentials and try again."
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Card className="mx-auto max-w-md">
      <CardHeader
        headingLevel="h1"
        title="Sign in to Textile Studio"
        description="Access your organization workspace and artwork jobs."
      />
      <CardContent className="space-y-4">
        {reason === "expired" && (
          <div
            role="status"
            className="rounded-md border border-status-warningBorder bg-status-warningBg p-3 text-sm text-status-warningText"
          >
            Your session has expired. Sign in again.
          </div>
        )}

        {errorMsg && <ErrorState compact message={errorMsg} />}

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <Input
            id="login-email"
            name="email"
            label="Work email"
            type="email"
            autoComplete="email"
            autoCapitalize="none"
            spellCheck={false}
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />

          <Input
            id="login-password"
            name="password"
            label="Password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />

          <Button
            type="submit"
            variant="primary"
            fullWidth
            loading={submitting}
            loadingText="Signing in..."
          >
            Sign in
          </Button>
        </form>
      </CardContent>

      <CardFooter className="text-sm">
        {allowSelfReg ? (
          <Link href="/register" className="font-medium text-accent hover:underline">
            Create an account
          </Link>
        ) : (
          <span className="text-xs text-muted">Access by organization invitation only.</span>
        )}
        <Link href="/accept-invitation" className="font-medium text-ink hover:underline">
          Accept invitation
        </Link>
      </CardFooter>
    </Card>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<SkeletonCard label="Loading sign-in form..." rows={3} />}>
      <LoginFormContent />
    </Suspense>
  );
}
