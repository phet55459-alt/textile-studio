"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState, type FormEvent } from "react";

import { ErrorState, SkeletonCard } from "@/components/feedback/states";
import { DotGrid, ShinyText, SpotlightCard } from "@/components/react-bits";
import { Badge } from "@/components/ui/badge";
import { Button, ButtonLink } from "@/components/ui/button";
import { CardContent, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import { ApiClientError, acceptInvitation, previewInvitation } from "@/services/api-client";
import type { InvitationPreview } from "@/types/api";

function AcceptInvitationContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { status, me, setAuthenticatedUser } = useAuth();
  const toast = useToast();

  const initialToken = searchParams.get("token") ?? "";
  const [tokenInput, setTokenInput] = useState(initialToken);
  const [preview, setPreview] = useState<InvitationPreview | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadPreview = useCallback(async (tok: string) => {
    const trimmed = tok.trim();
    if (trimmed.length < 16) {
      setPreview(null);
      return;
    }
    setLoadingPreview(true);
    setErrorMsg(null);
    try {
      const data = await previewInvitation(trimmed);
      setPreview(data);
    } catch (error) {
      setPreview(null);
      setErrorMsg(
        error instanceof ApiClientError ? error.message : "Could not load invitation details."
      );
    } finally {
      setLoadingPreview(false);
    }
  }, []);

  useEffect(() => {
    if (initialToken) {
      void loadPreview(initialToken);
    }
  }, [initialToken, loadPreview]);

  async function handlePreviewSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await loadPreview(tokenInput);
  }

  async function handleAccept() {
    if (submitting) {
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const updatedMe = await acceptInvitation(tokenInput.trim());
      setAuthenticatedUser(updatedMe);
      toast.success("Invitation accepted.");
      router.replace("/dashboard");
    } catch (error) {
      setErrorMsg(error instanceof ApiClientError ? error.message : "Failed to accept invitation.");
    } finally {
      setSubmitting(false);
    }
  }

  const returnPath = `/accept-invitation${tokenInput ? `?token=${encodeURIComponent(tokenInput)}` : ""}`;

  return (
    <div className="relative isolate flex min-h-[calc(100vh-9rem)] items-center justify-center py-6">
      <div className="pointer-events-none absolute inset-0 -z-10 overflow-hidden rounded-lg">
        <DotGrid dotSize={3} gap={24} baseColor="#273449" activeColor="#3979D8" opacity={0.5} />
      </div>
      <SpotlightCard spotlightColor="#3979D8" className="w-full max-w-lg shadow-overlay">
        <CardHeader
          headingLevel="h1"
          eyebrow={
            <ShinyText trigger="hover" className="text-[11px] font-semibold uppercase tracking-wider">
              Team Access
            </ShinyText>
          }
          title="Workspace Invitation"
          description="Review and accept your organization invitation using the email address invited by your workspace administrator."
        />
      <CardContent className="space-y-4">
        <form
          onSubmit={(e) => void handlePreviewSubmit(e)}
          className="flex flex-col gap-2 sm:flex-row sm:items-end"
        >
          <Input
            id="invite-token"
            name="token"
            label="Invitation token"
            hideLabel
            monospace
            type="text"
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="Paste invitation token"
            wrapperClassName="flex-1"
          />
          <Button
            type="submit"
            variant="outline"
            loading={loadingPreview}
            loadingText="Checking..."
            disabled={tokenInput.trim().length < 16}
          >
            Verify token
          </Button>
        </form>

        {errorMsg && <ErrorState compact message={errorMsg} />}

        {preview && (
          <div className="space-y-4 rounded-md border border-border bg-subtle p-4">
            <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-xs font-medium uppercase text-muted">Organization</dt>
                <dd className="mt-1 font-semibold text-ink">{preview.organization_name}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-muted">Assigned role</dt>
                <dd className="mt-1 font-medium text-ink">{preview.role_name}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-muted">Invited email</dt>
                <dd className="mt-1 break-all font-mono text-xs text-ink">{preview.email}</dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-muted">Status</dt>
                <dd className="mt-1">
                  <Badge variant={preview.status === "pending" ? "info" : "warning"} dot>
                    {preview.status}
                  </Badge>
                </dd>
              </div>
            </dl>

            {preview.status !== "pending" ? (
              <p className="text-sm text-status-warningText">
                This invitation is {preview.status} and can no longer be accepted.
              </p>
            ) : status === "authenticated" && me ? (
              <div className="space-y-3 border-t border-border-subtle pt-3">
                <p className="text-xs text-muted">
                  Signed in as <strong className="text-ink">{me.user.email}</strong>.
                </p>
                <Button
                  variant="primary"
                  loading={submitting}
                  loadingText="Accepting..."
                  onClick={() => void handleAccept()}
                >
                  Accept invitation
                </Button>
              </div>
            ) : (
              <div className="flex flex-wrap gap-2.5 border-t border-border-subtle pt-3">
                <ButtonLink
                  href={`/login?next=${encodeURIComponent(returnPath)}`}
                  variant="primary"
                >
                  Sign in to accept
                </ButtonLink>
                <ButtonLink href="/register" variant="outline">
                  Create account
                </ButtonLink>
              </div>
            )}
          </div>
        )}
      </CardContent>
      </SpotlightCard>
    </div>
  );
}

export default function AcceptInvitationPage() {
  return (
    <Suspense fallback={<SkeletonCard label="Loading invitation..." rows={3} />}>
      <AcceptInvitationContent />
    </Suspense>
  );
}
