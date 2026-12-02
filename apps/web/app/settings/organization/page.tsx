"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { ErrorState, SkeletonCard } from "@/components/feedback/states";
import { SettingsShell } from "@/components/layout/settings-shell";
import { ProtectedGate } from "@/components/protected-gate";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Checkbox, Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import {
  ApiClientError,
  getOrganizationSettings,
  updateOrganizationSettings,
} from "@/services/api-client";
import type { OrganizationDetail } from "@/types/api";

function OrganizationSettingsContent() {
  const { activeOrganization, workspaceRevision, refreshSession } = useAuth();
  const toast = useToast();

  const [org, setOrg] = useState<OrganizationDetail | null>(null);
  const [name, setName] = useState("");
  const [allowSelfApproval, setAllowSelfApproval] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadSettings = useCallback(async () => {
    if (!activeOrganization) {
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const data = await getOrganizationSettings(activeOrganization.organization_id);
      setOrg(data);
      setName(data.name);
      setAllowSelfApproval(Boolean(data.settings_json.allow_self_approval));
    } catch (error) {
      setErrorMsg(
        error instanceof ApiClientError ? error.message : "Failed to load organization settings."
      );
    } finally {
      setLoading(false);
    }
  }, [activeOrganization]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings, workspaceRevision]);

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeOrganization || saving) {
      return;
    }
    setSaving(true);
    setMessage(null);
    setErrorMsg(null);
    try {
      const updated = await updateOrganizationSettings(activeOrganization.organization_id, {
        name: name.trim(),
        settings_json: {
          allow_self_approval: allowSelfApproval,
          ai_training_opt_in: false,
        },
      });
      setOrg(updated);
      await refreshSession();
      setMessage("Organization settings saved.");
      toast.success("Organization settings saved.");
    } catch (error) {
      const nextErr = error instanceof ApiClientError ? error.message : "Failed to save settings.";
      setErrorMsg(nextErr);
      toast.error(nextErr);
    } finally {
      setSaving(false);
    }
  }

  return (
    <SettingsShell
      title="Organization Settings"
      description="Configure workspace identity and review governance rules."
    >
      {loading && <SkeletonCard label="Loading organization settings..." rows={3} />}

      {!loading && errorMsg && !org && (
        <ErrorState
          title="Could not load organization settings"
          message={errorMsg}
          onRetry={() => void loadSettings()}
        />
      )}

      {!loading && org && (
        <Card>
          <CardHeader
            title="Workspace Profile & Review Policy"
            description="Changes apply to all members inside the active organization."
            actions={
              <Badge variant="neutral" monospace>
                {org.slug}
              </Badge>
            }
          />
          <CardContent className="space-y-4">
            {message && (
              <div
                role="status"
                className="rounded-md border border-status-successBorder bg-status-successBg p-3 text-sm text-status-successText"
              >
                {message}
              </div>
            )}
            {errorMsg && <ErrorState compact message={errorMsg} />}

            <form onSubmit={(e) => void handleSave(e)} className="max-w-lg space-y-4">
              <Input
                id="org-name"
                name="organization_name"
                label="Workspace name"
                type="text"
                required
                minLength={2}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />

              <Checkbox
                id="allow-self-approval"
                label="Allow reviewers to approve their own revisions"
                description="When disabled (recommended), another authorized reviewer must approve submitted work."
                checked={allowSelfApproval}
                onChange={(e) => setAllowSelfApproval(e.target.checked)}
              />

              <div className="pt-1">
                <Button type="submit" variant="primary" loading={saving} loadingText="Saving...">
                  Save settings
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}
    </SettingsShell>
  );
}

export default function OrganizationSettingsPage() {
  return (
    <ProtectedGate requiredPermission="org:settings:manage">
      <OrganizationSettingsContent />
    </ProtectedGate>
  );
}
