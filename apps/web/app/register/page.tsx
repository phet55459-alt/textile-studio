"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { ErrorState } from "@/components/feedback/states";
import { DotGrid, ShinyText, SpotlightCard } from "@/components/react-bits";
import { Button, ButtonLink } from "@/components/ui/button";
import { CardContent, CardFooter, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/features/auth/auth-context";
import { ApiClientError, getAuthConfig, register } from "@/services/api-client";

export default function RegisterPage() {
  const router = useRouter();
  const { setAuthenticatedUser } = useAuth();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [confirmationMsg, setConfirmationMsg] = useState<string | null>(null);
  const [selfRegEnabled, setSelfRegEnabled] = useState<boolean | null>(null);

  useEffect(() => {
    void getAuthConfig()
      .then((cfg) => setSelfRegEnabled(cfg.allow_self_registration))
      .catch(() => setSelfRegEnabled(true));
  }, []);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) {
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    setConfirmationMsg(null);

    try {
      const res = await register({
        email,
        full_name: fullName,
        password,
        ...(organizationName.trim() ? { organization_name: organizationName.trim() } : {}),
      });
      if (res.requires_email_confirmation || !res.me) {
        setConfirmationMsg(res.message);
        return;
      }
      setAuthenticatedUser(res.me);
      router.replace(res.me.active_organization ? "/dashboard" : "/workspaces/select");
    } catch (error) {
      setErrorMsg(
        error instanceof ApiClientError ? error.message : "Could not complete registration."
      );
    } finally {
      setSubmitting(false);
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
            className="rounded-md border border-status-successBorder bg-status-successBg p-3 text-sm text-status-successText"
          >
            <p className="font-medium">Check your email</p>
            <p className="mt-1">{confirmationMsg}</p>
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

          <Input
            id="reg-password"
            name="password"
            label="Password"
            hint="Minimum 8 characters with uppercase, lowercase, numbers, or symbol."
            type="password"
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
          >
            Create account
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
