"use client";

import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { SubNavTabs } from "@/components/ui/tabs";
import { useAuth } from "@/features/auth/auth-context";

export interface SettingsShellProps {
  title: string;
  description: string;
  actions?: ReactNode;
  children: ReactNode;
}

/** Shared settings frame providing consistent breadcrumbs, sub-navigation, and workspace header. */
export function SettingsShell({ title, description, actions, children }: SettingsShellProps) {
  const pathname = usePathname();
  const { activeOrganization, hasPermission } = useAuth();

  const navItems = [
    ...(hasPermission("org:settings:manage")
      ? [
          {
            href: "/settings/organization",
            label: "Organization",
            active: pathname === "/settings/organization",
          },
        ]
      : []),
    ...(hasPermission("member:manage")
      ? [
          {
            href: "/settings/members",
            label: "Members & Roles",
            active: pathname === "/settings/members",
          },
        ]
      : []),
    ...(hasPermission("audit:view")
      ? [
          {
            href: "/settings/audit",
            label: "Audit Log",
            active: pathname === "/settings/audit",
          },
        ]
      : []),
  ];

  return (
    <div className="space-y-5">
      <PageHeader
        title={title}
        description={description}
        breadcrumbs={[
          { label: "Dashboard", href: "/dashboard" },
          { label: "Settings", href: "/settings/organization" },
          { label: title },
        ]}
        meta={
          activeOrganization && (
            <Badge variant="neutral" monospace>
              {activeOrganization.organization_slug}
            </Badge>
          )
        }
        actions={actions}
      />

      {navItems.length > 0 && <SubNavTabs label="Workspace settings" items={navItems} />}

      {children}
    </div>
  );
}
