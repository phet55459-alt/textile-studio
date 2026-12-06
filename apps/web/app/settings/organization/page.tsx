"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { ErrorState, SkeletonCard } from "@/components/feedback/states";
import { SettingsShell } from "@/components/layout/settings-shell";
import { ProtectedGate } from "@/components/protected-gate";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Checkbox, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import {
  ApiClientError,
  getOrganizationSettings,
  updateOrganizationSettings,
} from "@/services/api-client";
import type { OrganizationDetail } from "@/types/api";

const TIMEZONE_OPTIONS = [
  { value: "UTC", label: "UTC (Coordinated Universal Time)" },
  { value: "Asia/Kolkata", label: "Asia/Kolkata (IST)" },
  { value: "Europe/London", label: "Europe/London (GMT/BST)" },
  { value: "Europe/Paris", label: "Europe/Paris (CET/CEST)" },
  { value: "America/New_York", label: "America/New_York (ET)" },
  { value: "America/Los_Angeles", label: "America/Los_Angeles (PT)" },
  { value: "Asia/Tokyo", label: "Asia/Tokyo (JST)" },
];

function OrganizationSettingsContent() {
  const { activeOrganization, workspaceRevision, refreshSession } = useAuth();
  const toast = useToast();

  const [org, setOrg] = useState<OrganizationDetail | null>(null);
  const [name, setName] = useState("");
  const [allowSelfApproval, setAllowSelfApproval] = useState(false);
  const [defaultTimezone, setDefaultTimezone] = useState("UTC");
  const [workspaceNotes, setWorkspaceNotes] = useState("");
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
      setDefaultTimezone(data.settings_json.default_timezone || "UTC");
      setWorkspaceNotes(data.settings_json.workspace_notes ?? "");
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
          default_timezone: defaultTimezone || "UTC",
          workspace_notes: workspaceNotes.trim() || null,
        },
      });
      setOrg(updated);
      setName(updated.name);
      setAllowSelfApproval(Boolean(updated.settings_json.allow_self_approval));
      setDefaultTimezone(updated.settings_json.default_timezone || "UTC");
      setWorkspaceNotes(updated.settings_json.workspace_notes ?? "");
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

              <Select
                id="org-timezone"
                name="default_timezone"
                label="Default workspace timezone"
                value={defaultTimezone}
                onChange={(e) => setDefaultTimezone(e.target.value)}
                options={
                  TIMEZONE_OPTIONS.some((item) => item.value === defaultTimezone)
                    ? TIMEZONE_OPTIONS
                    : [{ value: defaultTimezone, label: defaultTimezone }, ...TIMEZONE_OPTIONS]
                }
              />

              <Input
                id="org-notes"
                name="workspace_notes"
                label="Workspace studio notes (optional)"
                type="text"
                maxLength={500}
                placeholder="Shift schedule, prepress contact notes, or workspace guidance"
                value={workspaceNotes}
                onChange={(e) => setWorkspaceNotes(e.target.value)}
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
