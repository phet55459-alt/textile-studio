"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { EmptyState, ErrorState, SkeletonTable, TruncatedText } from "@/components/feedback/states";
import { SettingsShell } from "@/components/layout/settings-shell";
import { ProtectedGate } from "@/components/protected-gate";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { UserIcon } from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { DataTable, TablePagination, type TableColumn } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { Tooltip } from "@/components/ui/tooltip";
import { useAuth } from "@/features/auth/auth-context";
import {
  ApiClientError,
  createInvitation,
  listInvitations,
  listOrganizationMembers,
  removeOrganizationMember,
  revokeInvitation,
  updateMemberRole,
} from "@/services/api-client";
import type { InvitationSummary, OrgRole, OrganizationMemberDetail } from "@/types/api";

const ROLE_OPTIONS: { value: OrgRole; label: string }[] = [
  { value: "owner_admin", label: "Owner / Admin" },
  { value: "designer", label: "Designer" },
  { value: "prepress_operator", label: "Prepress Operator" },
  { value: "reviewer_approver", label: "Reviewer / Approver" },
  { value: "viewer", label: "Viewer" },
];

type PendingConfirmation =
  | { type: "remove-member"; membershipId: string; email: string }
  | { type: "revoke-invite"; invitationId: string; email: string }
  | null;

const PAGE_SIZE = 15;

function MembersSettingsContent() {
  const { me, activeOrganization, workspaceRevision } = useAuth();
  const toast = useToast();

  const [members, setMembers] = useState<OrganizationMemberDetail[]>([]);
  const [invitations, setInvitations] = useState<InvitationSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<OrgRole>("designer");
  const [devTokenBanner, setDevTokenBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [confirmState, setConfirmState] = useState<PendingConfirmation>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [memberPage, setMemberPage] = useState(1);

  const loadData = useCallback(async () => {
    if (!activeOrganization) {
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const [mList, iList] = await Promise.all([
        listOrganizationMembers(activeOrganization.organization_id),
        listInvitations(activeOrganization.organization_id),
      ]);
      setMembers(mList);
      setInvitations(iList);
    } catch (error) {
      setErrorMsg(error instanceof ApiClientError ? error.message : "Failed to load members.");
    } finally {
      setLoading(false);
    }
  }, [activeOrganization]);

  useEffect(() => {
    void loadData();
  }, [loadData, workspaceRevision]);

  async function handleInvite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeOrganization || submitting) {
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    setDevTokenBanner(null);
    try {
      const res = await createInvitation(activeOrganization.organization_id, {
        email: inviteEmail,
        role_key: inviteRole,
      });
      setInviteEmail("");
      if (res.dev_accept_token) {
        setDevTokenBanner(
          `Dev outbox token for ${res.invitation.email}: /accept-invitation?token=${res.dev_accept_token}`
        );
      }
      toast.success(`Invitation created for ${res.invitation.email}.`);
      await loadData();
    } catch (error) {
      const msg = error instanceof ApiClientError ? error.message : "Failed to send invitation.";
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleRoleChange(membershipId: string, nextRole: OrgRole) {
    if (!activeOrganization) {
      return;
    }
    setErrorMsg(null);
    try {
      await updateMemberRole(activeOrganization.organization_id, membershipId, nextRole);
      toast.success("Member role updated.");
      await loadData();
    } catch (error) {
      const msg = error instanceof ApiClientError ? error.message : "Failed to update role.";
      setErrorMsg(msg);
      toast.error(msg);
    }
  }

  async function handleConfirmedAction() {
    if (!activeOrganization || !confirmState || confirmBusy) {
      return;
    }
    setConfirmBusy(true);
    setErrorMsg(null);
    try {
      if (confirmState.type === "remove-member") {
        await removeOrganizationMember(
          activeOrganization.organization_id,
          confirmState.membershipId
        );
        toast.success(`Removed ${confirmState.email} from the workspace.`);
      } else {
        await revokeInvitation(activeOrganization.organization_id, confirmState.invitationId);
        toast.info(`Revoked invitation for ${confirmState.email}.`);
      }
      setConfirmState(null);
      await loadData();
    } catch (error) {
      const msg =
        error instanceof ApiClientError ? error.message : "Could not complete the operation.";
      setErrorMsg(msg);
      toast.error(msg);
      setConfirmState(null);
    } finally {
      setConfirmBusy(false);
    }
  }

  const pagedMembers = members.slice((memberPage - 1) * PAGE_SIZE, memberPage * PAGE_SIZE);

  const memberColumns: TableColumn<OrganizationMemberDetail>[] = [
    {
      key: "member",
      header: "Member",
      widthClassName: "min-w-[14rem]",
      render: (m) => {
        const isSelf = me?.user.id === m.user_id;
        return (
          <div className="min-w-0 max-w-[20rem]">
            <p className="ts-truncate font-medium text-ink">
              {m.full_name}{" "}
              {isSelf && (
                <Badge variant="accent" className="ml-1">
                  You
                </Badge>
              )}
            </p>
            <TruncatedText text={m.email} monospace className="text-xs text-muted" />
          </div>
        );
      },
    },
    {
      key: "role",
      header: "Role",
      widthClassName: "min-w-[13rem]",
      render: (m) => {
        const isSelf = me?.user.id === m.user_id;
        const selectEl = (
          <Select
            label={`Role for ${m.email}`}
            hideLabel
            disabled={isSelf}
            value={m.role_key}
            options={ROLE_OPTIONS}
            onChange={(e) => void handleRoleChange(m.membership_id, e.target.value as OrgRole)}
          />
        );
        if (isSelf) {
          return <Tooltip content="Users cannot change their own role.">{selectEl}</Tooltip>;
        }
        return selectEl;
      },
    },
    {
      key: "status",
      header: "Status",
      render: (m) => (
        <Badge variant={m.status === "active" ? "success" : "neutral"} dot>
          {m.status}
        </Badge>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      align: "right",
      render: (m) => {
        const isSelf = me?.user.id === m.user_id;
        return (
          <Button
            variant="danger"
            size="sm"
            disabled={isSelf}
            onClick={() =>
              setConfirmState({
                type: "remove-member",
                membershipId: m.membership_id,
                email: m.email,
              })
            }
          >
            Remove
          </Button>
        );
      },
    },
  ];

  const invitationColumns: TableColumn<InvitationSummary>[] = [
    {
      key: "email",
      header: "Invited Email",
      widthClassName: "min-w-[14rem]",
      render: (inv) => (
        <TruncatedText text={inv.email} monospace className="max-w-[20rem] text-xs text-ink" />
      ),
    },
    {
      key: "role",
      header: "Assigned Role",
      render: (inv) => <span className="text-sm text-ink">{inv.role_name}</span>,
    },
    {
      key: "status",
      header: "Status",
      render: (inv) => (
        <Badge
          variant={
            inv.status === "pending" ? "info" : inv.status === "accepted" ? "success" : "neutral"
          }
          dot
        >
          {inv.status}
        </Badge>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      align: "right",
      render: (inv) =>
        inv.status === "pending" ? (
          <Button
            variant="outline"
            size="sm"
            onClick={() =>
              setConfirmState({
                type: "revoke-invite",
                invitationId: inv.id,
                email: inv.email,
              })
            }
          >
            Revoke
          </Button>
        ) : (
          <span className="text-xs text-muted">—</span>
        ),
    },
  ];

  return (
    <SettingsShell
      title="Members & Roles"
      description="Manage workspace team memberships, role assignments, and pending invitations."
    >
      {errorMsg && <ErrorState compact message={errorMsg} onRetry={() => void loadData()} />}

      {devTokenBanner && (
        <div
          role="status"
          className="rounded-md border border-status-successBorder bg-status-successBg p-3 font-mono text-xs text-status-successText"
        >
          {devTokenBanner}
        </div>
      )}

      <Card>
        <CardHeader
          title="Invite Member"
          description="Send a workspace invitation with the member's starting role."
        />
        <CardContent>
          <form
            onSubmit={(e) => void handleInvite(e)}
            className="flex flex-col gap-3 sm:flex-row sm:items-end"
          >
            <Input
              id="inv-email"
              name="invite_email"
              label="Email address"
              type="email"
              required
              placeholder="teammate@company.com"
              value={inviteEmail}
              onChange={(e) => setInviteEmail(e.target.value)}
              wrapperClassName="flex-1"
            />
            <Select
              id="inv-role"
              name="invite_role"
              label="Role"
              value={inviteRole}
              onChange={(e) => setInviteRole(e.target.value as OrgRole)}
              options={ROLE_OPTIONS}
              wrapperClassName="sm:w-56"
            />
            <Button type="submit" variant="primary" loading={submitting} loadingText="Inviting...">
              Send invitation
            </Button>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader
          title="Organization Members"
          description="Active members within this isolated workspace."
          actions={
            <Badge variant="neutral" monospace>
              {members.length} total
            </Badge>
          }
        />
        <CardContent>
          {loading ? (
            <SkeletonTable label="Loading organization members..." rows={4} />
          ) : (
            <>
              <DataTable
                caption="Organization Members"
                columns={memberColumns}
                rows={pagedMembers}
                getRowKey={(m) => m.membership_id}
                emptyState={
                  <EmptyState
                    icon={<UserIcon className="h-4 w-4" />}
                    title="No organization members found"
                    description="Invite team members above to collaborate on workspace jobs."
                  />
                }
              />
              {members.length > PAGE_SIZE && (
                <TablePagination
                  page={memberPage}
                  pageSize={PAGE_SIZE}
                  totalItems={members.length}
                  onPageChange={setMemberPage}
                />
              )}
            </>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader
          title="Invitations"
          description="Pending, accepted, and revoked workspace invitations."
          actions={
            <Badge variant="neutral" monospace>
              {invitations.length} records
            </Badge>
          }
        />
        <CardContent>
          {loading ? (
            <SkeletonTable label="Loading workspace invitations..." rows={2} />
          ) : (
            <DataTable
              caption="Workspace Invitations"
              dense
              columns={invitationColumns}
              rows={invitations}
              getRowKey={(inv) => inv.id}
              emptyState={
                <EmptyState
                  title="No workspace invitations yet"
                  description="Invitations sent to collaborators will appear here until accepted or revoked."
                />
              }
            />
          )}
        </CardContent>
      </Card>

      <ConfirmDialog
        open={confirmState !== null}
        onCancel={() => {
          if (!confirmBusy) {
            setConfirmState(null);
          }
        }}
        onConfirm={() => void handleConfirmedAction()}
        loading={confirmBusy}
        tone="danger"
        title={
          confirmState?.type === "remove-member"
            ? "Remove workspace member?"
            : "Revoke workspace invitation?"
        }
        description={
          confirmState?.type === "remove-member" ? (
            <>
              Removing <strong className="font-mono text-ink">{confirmState.email}</strong>{" "}
              immediately revokes their access to all projects and sessions inside this
              organization.
            </>
          ) : confirmState ? (
            <>
              Revoking the invitation for{" "}
              <strong className="font-mono text-ink">{confirmState.email}</strong> invalidates their
              pending invite link.
            </>
          ) : null
        }
        confirmLabel={
          confirmState?.type === "remove-member" ? "Remove member" : "Revoke invitation"
        }
      />
    </SettingsShell>
  );
}

export default function MembersSettingsPage() {
  return (
    <ProtectedGate requiredPermission="member:manage">
      <MembersSettingsContent />
    </ProtectedGate>
  );
}
