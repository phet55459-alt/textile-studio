"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { EmptyState, ErrorState, TruncatedText } from "@/components/feedback/states";
import { PageHeader } from "@/components/layout/page-header";
import { ProtectedGate } from "@/components/protected-gate";
import { SpotlightCard } from "@/components/react-bits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CardContent, CardHeader } from "@/components/ui/card";
import { BuildingIcon } from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/features/auth/auth-context";
import { ApiClientError } from "@/services/api-client";

export default function SelectWorkspacePage() {
  const router = useRouter();
  const { me, activeOrganization, switchOrganization, createWorkspace } = useAuth();
  const toast = useToast();

  const [newOrgName, setNewOrgName] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function handleSelect(orgId: string, orgName: string) {
    setBusyId(orgId);
    setErrorMsg(null);
    try {
      await switchOrganization(orgId);
      toast.info(`Switched active workspace to ${orgName}.`);
      router.push("/dashboard");
    } catch (error) {
      setErrorMsg(error instanceof ApiClientError ? error.message : "Could not switch workspace.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (creating || !newOrgName.trim()) {
      return;
    }
    setCreating(true);
    setErrorMsg(null);
    try {
      const name = newOrgName.trim();
      await createWorkspace(name);
      setNewOrgName("");
      toast.success(`Created workspace "${name}".`);
      router.push("/dashboard");
    } catch (error) {
      setErrorMsg(error instanceof ApiClientError ? error.message : "Could not create workspace.");
    } finally {
      setCreating(false);
    }
  }

  return (
    <ProtectedGate requireWorkspace={false}>
      <div className="space-y-5">
        <PageHeader
          title="Organization Workspaces"
          description="Select an organization workspace to open, or create a new tenant-isolated workspace."
          breadcrumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Workspaces" }]}
        />

        {errorMsg && <ErrorState compact message={errorMsg} />}

        <SpotlightCard spotlightColor="#3979D8">
          <CardHeader
            title="Your Workspace Memberships"
            actions={
              <Badge variant="neutral" monospace>
                {me?.memberships.length ?? 0} workspaces
              </Badge>
            }
          />
          <CardContent>
            {me && me.memberships.length > 0 ? (
              <ul className="divide-y divide-border-subtle rounded-md border border-border-subtle">
                {me.memberships.map((m) => {
                  const isActive = activeOrganization?.organization_id === m.organization_id;
                  return (
                    <li
                      key={m.membership_id}
                      className="flex flex-wrap items-center justify-between gap-4 p-4"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <TruncatedText
                            text={m.organization_name}
                            className="max-w-[22rem] text-sm font-semibold text-ink"
                          />
                          {isActive && (
                            <Badge variant="success" dot>
                              Active
                            </Badge>
                          )}
                        </div>
                        <p className="mt-1 text-xs text-muted">
                          Role: <span className="text-ink-secondary">{m.role_name}</span> · Slug:{" "}
                          <span className="font-mono">{m.organization_slug}</span>
                        </p>
                      </div>
                      <Button
                        variant={isActive ? "secondary" : "outline"}
                        loading={busyId === m.organization_id}
                        loadingText="Opening..."
                        onClick={() => void handleSelect(m.organization_id, m.organization_name)}
                      >
                        {isActive ? "Active workspace" : "Open workspace"}
                      </Button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <EmptyState
                icon={<BuildingIcon className="h-4 w-4" />}
                title="No workspace memberships yet"
                description="Create a workspace below or accept an invitation from your team administrator."
              />
            )}
          </CardContent>
        </SpotlightCard>

        <SpotlightCard spotlightColor="#3979D8">
          <CardHeader
            title="Create New Workspace"
            description="Creates a separate organization tenant with you assigned as Owner / Admin."
          />
          <CardContent>
            <form
              onSubmit={(e) => void handleCreate(e)}
              className="flex flex-col gap-3 sm:flex-row sm:items-end"
            >
              <Input
                id="new-org-name"
                name="organization_name"
                label="Workspace name"
                type="text"
                required
                minLength={2}
                placeholder="e.g. Chiripal Print Studio"
                value={newOrgName}
                onChange={(e) => setNewOrgName(e.target.value)}
                wrapperClassName="flex-1"
              />
              <Button type="submit" variant="primary" loading={creating} loadingText="Creating...">
                Create workspace
              </Button>
            </form>
          </CardContent>
        </SpotlightCard>
      </div>
    </ProtectedGate>
  );
}
