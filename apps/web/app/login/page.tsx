"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState, type FormEvent } from "react";

import { ErrorState, SkeletonCard } from "@/components/feedback/states";
import { DotGrid, ShinyText, SpotlightCard } from "@/components/react-bits";
import { Button } from "@/components/ui/button";
import { CardContent, CardFooter, CardHeader } from "@/components/ui/card";
import { Input, PasswordInput } from "@/components/ui/input";
import { useAuth } from "@/features/auth/auth-context";
import {
  ApiClientError,
  getAuthConfig,
  login,
  resendConfirmationEmail,
} from "@/services/api-client";

const RESEND_COOLDOWN_SECONDS = 60;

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
  const submittingRef = useRef(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [unconfirmedEmail, setUnconfirmedEmail] = useState<string | null>(null);
  const [linkNotice, setLinkNotice] = useState<{
    kind: "success" | "expired";
    message: string;
  } | null>(null);
  const [resending, setResending] = useState(false);
  const [resendFeedback, setResendFeedback] = useState<{
    kind: "success" | "warning" | "error";
    message: string;
  } | null>(null);
  const [resendCooldown, setResendCooldown] = useState(0);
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
    if (typeof window === "undefined") {
      return;
    }
    const rawHash = window.location.hash.startsWith("#")
      ? window.location.hash.slice(1)
      : window.location.hash;
    if (!rawHash) {
      return;
    }
    const params = new URLSearchParams(rawHash);
    const errorCode = params.get("error_code");
    const errType = params.get("error");
    const flowType = params.get("type");
    const hasAccessToken = params.has("access_token");

    if (errorCode === "otp_expired" || errType === "access_denied") {
      setLinkNotice({
        kind: "expired",
        message:
          "That email confirmation link has expired or was already used. Enter your email below to request a new link.",
      });
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
    } else if (flowType === "signup" || hasAccessToken) {
      setLinkNotice({
        kind: "success",
        message: "Your email address is confirmed. Sign in below to access your workspace.",
      });
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
    }
  }, []);

  useEffect(() => {
    if (resendCooldown <= 0) {
      return;
    }
    const timer = window.setInterval(() => {
      setResendCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [resendCooldown]);

  useEffect(() => {
    if (status === "authenticated") {
      router.replace(nextPath);
    }
  }, [nextPath, router, status]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting || submittingRef.current) {
      return;
    }
    submittingRef.current = true;
    setSubmitting(true);
    setErrorMsg(null);
    setUnconfirmedEmail(null);
    setResendFeedback(null);
    clearExpiredNotice();

    try {
      const res = await login({ email, password });
      setAuthenticatedUser(res.me, res.session_expires_at);
      if (res.me.memberships.length > 1 && !res.me.active_organization_id) {
        router.replace("/workspaces/select");
      } else {
        router.replace(nextPath);
      }
    } catch (error) {
      if (error instanceof ApiClientError && error.code === "EMAIL_NOT_CONFIRMED") {
        setUnconfirmedEmail(email.trim());
        setErrorMsg(null);
      } else {
        setErrorMsg(
          error instanceof ApiClientError
            ? error.message
            : "Sign-in failed. Check your credentials and try again."
        );
      }
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  async function handleResendConfirmation() {
    const targetEmail = (unconfirmedEmail ?? email).trim();
    if (!targetEmail) {
      setResendFeedback({
        kind: "error",
        message: "Enter your work email address above before resending.",
      });
      return;
    }
    if (resending || resendCooldown > 0) {
      return;
    }
    setResending(true);
    setResendFeedback(null);
    try {
      const res = await resendConfirmationEmail({ email: targetEmail });
      setResendFeedback({ kind: "success", message: res.message });
      setResendCooldown(RESEND_COOLDOWN_SECONDS);
    } catch (error) {
      if (
        error instanceof ApiClientError &&
        (error.statusCode === 429 || error.code === "AUTH_PROVIDER_RATE_LIMITED")
      ) {
        const waitSeconds = Math.max(error.retryAfterSeconds ?? RESEND_COOLDOWN_SECONDS, RESEND_COOLDOWN_SECONDS);
        setResendCooldown(waitSeconds);
        setResendFeedback({ kind: "warning", message: error.message });
      } else {
        setResendFeedback({
          kind: "error",
          message:
            error instanceof ApiClientError
              ? error.message
              : "Could not resend confirmation email. Try again shortly.",
        });
      }
    } finally {
      setResending(false);
    }
  }

  return (
    <div className="relative isolate flex min-h-[calc(100vh-9rem)] items-center justify-center py-6">
      <div className="pointer-events-none absolute inset-0 -z-10 overflow-hidden rounded-lg">
        <DotGrid
          dotSize={3}
          gap={24}
          baseColor="#273449"
          activeColor="#3979D8"
          opacity={0.55}
          fade={0.45}
        />
      </div>

      <SpotlightCard spotlightColor="#3979D8" className="w-full max-w-md shadow-overlay">
        <CardHeader
          headingLevel="h1"
          eyebrow={
            <ShinyText trigger="hover" className="text-[11px] font-semibold uppercase tracking-wider">
              Prepress Studio Access
            </ShinyText>
          }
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

          {linkNotice && (
            <div
              role="status"
              className={
                linkNotice.kind === "success"
                  ? "rounded-md border border-status-successBorder bg-status-successBg p-3 text-sm text-status-successText"
                  : "space-y-2 rounded-md border border-status-warningBorder bg-status-warningBg p-3 text-sm text-status-warningText"
              }
            >
              <p>{linkNotice.message}</p>
              {linkNotice.kind === "expired" && (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  loading={resending}
                  loadingText="Sending..."
                  disabled={resendCooldown > 0}
                  onClick={() => void handleResendConfirmation()}
                >
                  {resendCooldown > 0
                    ? `Resend in ${resendCooldown}s`
                    : "Resend confirmation email"}
                </Button>
              )}
            </div>
          )}

          {unconfirmedEmail && (
            <div
              role="alert"
              className="space-y-2 rounded-md border border-status-warningBorder bg-status-warningBg p-3 text-sm text-status-warningText"
            >
              <p className="font-medium">Confirm your email address before signing in</p>
              <p>
                We require email verification for{" "}
                <span className="font-medium">{unconfirmedEmail}</span>. Check your Inbox and
                Spam/Junk folder for the confirmation link.
              </p>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                loading={resending}
                loadingText="Sending..."
                disabled={resendCooldown > 0}
                onClick={() => void handleResendConfirmation()}
              >
                {resendCooldown > 0
                  ? `Resend available in ${resendCooldown}s`
                  : "Resend confirmation email"}
              </Button>
            </div>
          )}

          {resendFeedback && (
            <div
              role={resendFeedback.kind === "error" ? "alert" : "status"}
              className={
                resendFeedback.kind === "success"
                  ? "rounded-md border border-status-successBorder bg-status-successBg p-3 text-sm text-status-successText"
                  : resendFeedback.kind === "warning"
                    ? "rounded-md border border-status-warningBorder bg-status-warningBg p-3 text-sm text-status-warningText"
                    : "rounded-md border border-status-errorBorder bg-status-errorBg p-3 text-sm text-status-errorText"
              }
            >
              {resendFeedback.message}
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

            <PasswordInput
              id="login-password"
              name="password"
              label="Password"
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

        <CardFooter className="bg-subtle/60 text-sm">
          {allowSelfReg ? (
            <Link href="/register" className="font-medium text-accent-text hover:underline">
              Create an account
            </Link>
          ) : (
            <span className="text-xs text-muted">Access by organization invitation only.</span>
          )}
          <Link href="/accept-invitation" className="font-medium text-ink hover:underline">
            Accept invitation
          </Link>
        </CardFooter>
      </SpotlightCard>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<SkeletonCard label="Loading sign-in form..." rows={3} />}>
      <LoginFormContent />
    </Suspense>
  );
}
