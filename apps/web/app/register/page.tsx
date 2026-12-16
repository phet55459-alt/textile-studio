"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { ErrorState } from "@/components/feedback/states";
import { DotGrid, ShinyText, SpotlightCard } from "@/components/react-bits";
import { Button, ButtonLink } from "@/components/ui/button";
import { CardContent, CardFooter, CardHeader } from "@/components/ui/card";
import { Input, PasswordInput } from "@/components/ui/input";
import { useAuth } from "@/features/auth/auth-context";
import {
  ApiClientError,
  getAuthConfig,
  register,
  resendConfirmationEmail,
} from "@/services/api-client";

const RESEND_COOLDOWN_SECONDS = 60;

export default function RegisterPage() {
  const router = useRouter();
  const { setAuthenticatedUser } = useAuth();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);
  const [submitCooldown, setSubmitCooldown] = useState(0);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [rateLimitNotice, setRateLimitNotice] = useState<string | null>(null);
  const [confirmationMsg, setConfirmationMsg] = useState<string | null>(null);
  const [confirmedTargetEmail, setConfirmedTargetEmail] = useState<string | null>(null);
  const [resending, setResending] = useState(false);
  const [resendFeedback, setResendFeedback] = useState<{
    kind: "success" | "warning" | "error";
    message: string;
  } | null>(null);
  const [resendCooldown, setResendCooldown] = useState(0);
  const [selfRegEnabled, setSelfRegEnabled] = useState<boolean | null>(null);

  useEffect(() => {
    void getAuthConfig()
      .then((cfg) => setSelfRegEnabled(cfg.allow_self_registration))
      .catch(() => setSelfRegEnabled(true));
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
    if (submitCooldown <= 0) {
      return;
    }
    const timer = window.setInterval(() => {
      setSubmitCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [submitCooldown]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting || submittingRef.current || submitCooldown > 0) {
      return;
    }
    submittingRef.current = true;
    setSubmitting(true);
    setErrorMsg(null);
    setRateLimitNotice(null);
    setConfirmationMsg(null);
    setResendFeedback(null);

    try {
      const normalizedEmail = email.trim();
      const res = await register({
        email: normalizedEmail,
        full_name: fullName,
        password,
        ...(organizationName.trim() ? { organization_name: organizationName.trim() } : {}),
      });
      if (res.requires_email_confirmation || !res.me) {
        setConfirmedTargetEmail(normalizedEmail);
        setConfirmationMsg(res.message);
        setResendCooldown(RESEND_COOLDOWN_SECONDS);
        return;
      }
      setAuthenticatedUser(res.me);
      router.replace(res.me.active_organization ? "/dashboard" : "/workspaces/select");
    } catch (error) {
      if (
        error instanceof ApiClientError &&
        (error.statusCode === 429 ||
          error.code === "AUTH_PROVIDER_RATE_LIMITED" ||
          error.code === "RATE_LIMIT_EXCEEDED")
      ) {
        const waitSeconds = Math.max(
          error.retryAfterSeconds ?? RESEND_COOLDOWN_SECONDS,
          RESEND_COOLDOWN_SECONDS
        );
        setSubmitCooldown(waitSeconds);
        setRateLimitNotice(error.message);
      } else {
        setErrorMsg(
          error instanceof ApiClientError ? error.message : "Could not complete registration."
        );
      }
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  async function handleResendConfirmation() {
    const targetEmail = (confirmedTargetEmail ?? email).trim();
    if (!targetEmail || resending || resendCooldown > 0) {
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

  if (selfRegEnabled === false) {
    return (
      <div className="relative isolate flex min-h-[calc(100vh-9rem)] items-center justify-center py-6">
        <div className="pointer-events-none absolute inset-0 -z-10 overflow-hidden rounded-lg">
          <DotGrid dotSize={3} gap={24} baseColor="#273449" activeColor="#3979D8" opacity={0.5} />
        </div>
        <SpotlightCard spotlightColor="#3979D8" className="w-full max-w-md shadow-overlay">
          <CardHeader
            headingLevel="h1"
            title="Registration Disabled"
            description="Self-registration is currently disabled. Ask your organization Owner/Admin for an invitation link, or sign in with an existing account."
          />
          <CardContent>
            <ButtonLink href="/login" variant="primary">
              Go to sign in
            </ButtonLink>
          </CardContent>
        </SpotlightCard>
      </div>
    );
  }

  return (
    <div className="relative isolate flex min-h-[calc(100vh-9rem)] items-center justify-center py-6">
      <div className="pointer-events-none absolute inset-0 -z-10 overflow-hidden rounded-lg">
        <DotGrid dotSize={3} gap={24} baseColor="#273449" activeColor="#3979D8" opacity={0.5} />
      </div>
      <SpotlightCard spotlightColor="#3979D8" className="w-full max-w-md shadow-overlay">
        <CardHeader
          headingLevel="h1"
          eyebrow={
            <ShinyText trigger="hover" className="text-[11px] font-semibold uppercase tracking-wider">
              Workspace Onboarding
            </ShinyText>
          }
          title="Create your account"
          description="Optionally create an initial organization workspace, or register solo to accept an invitation."
        />
      <CardContent className="space-y-4">
        {confirmationMsg && (
          <div
            role="status"
            className="space-y-2 rounded-md border border-status-successBorder bg-status-successBg p-3 text-sm text-status-successText"
          >
            <p className="font-medium">Check your email</p>
            <p>{confirmationMsg}</p>
            {confirmedTargetEmail && (
              <p>
                Sent to <span className="font-medium">{confirmedTargetEmail}</span>. Check your
                Inbox and Spam/Junk folder if it does not arrive within a minute.
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2 pt-1">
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
              <Link href="/login" className="text-xs font-medium text-accent-text hover:underline">
                Go to sign in
              </Link>
            </div>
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

        {rateLimitNotice && (
          <div
            role="status"
            className="space-y-1 rounded-md border border-status-warningBorder bg-status-warningBg p-3 text-sm text-status-warningText"
          >
            <p className="font-medium">Email sending limit reached</p>
            <p>{rateLimitNotice}</p>
            <p className="text-xs">
              Already created an account?{" "}
              <Link href="/login" className="font-medium underline">
                Go to sign in
              </Link>
              .
            </p>
          </div>
        )}

        {errorMsg && <ErrorState compact message={errorMsg} />}

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <Input
            id="reg-name"
            name="full_name"
            label="Full name"
            type="text"
            autoComplete="name"
            required
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
          />

          <Input
            id="reg-email"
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
            id="reg-password"
            name="password"
            label="Password"
            hint="Minimum 8 characters with uppercase, lowercase, numbers, or symbol."
            autoComplete="new-password"
            minLength={8}
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />

          <Input
            id="reg-org"
            name="organization_name"
            label="Organization / workspace name (optional)"
            type="text"
            placeholder="Leave blank if joining via invitation"
            value={organizationName}
            onChange={(e) => setOrganizationName(e.target.value)}
          />

          <Button
            type="submit"
            variant="primary"
            fullWidth
            loading={submitting}
            loadingText="Creating account..."
            disabled={submitCooldown > 0}
          >
            {submitCooldown > 0 ? `Try again in ${submitCooldown}s` : "Create account"}
          </Button>
        </form>
      </CardContent>

        <CardFooter className="bg-subtle/60 text-sm">
          <span className="text-muted">Already have an account?</span>
          <Link href="/login" className="font-medium text-accent-text hover:underline">
            Sign in
          </Link>
        </CardFooter>
      </SpotlightCard>
    </div>
  );
}
