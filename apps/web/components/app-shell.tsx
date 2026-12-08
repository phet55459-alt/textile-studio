"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DropdownMenu, type DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { tip } from "@/components/ui/hint-layer";
import {
  BuildingIcon,
  CloseIcon,
  FolderIcon,
  GridIcon,
  LogOutIcon,
  MenuIcon,
  PlusIcon,
  SettingsIcon,
  SidebarCollapseIcon,
  SidebarExpandIcon,
  SparkleIcon,
  UserIcon,
} from "@/components/ui/icons";
import { useAuth } from "@/features/auth/auth-context";
import { cn } from "@/lib/cn";

interface NavEntry {
  href: string;
  matchPrefix: string;
  label: string;
  /** One line shown on hover: what the page is for. */
  hint: string;
  icon: ReactNode;
}

/**
 * Responsive application shell providing collapsible desktop sidebar navigation,
 * accessible modal drawer for narrow screens, workspace selector, and user menu.
 */
export function AppShell({ children }: Readonly<{ children: ReactNode }>) {
  const pathname = usePathname();
  const router = useRouter();
  const { status, me, activeOrganization, hasPermission, switchOrganization, signOut } = useAuth();

  const [switching, setSwitching] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const drawerRef = useRef<HTMLDialogElement>(null);
  const previousDrawerFocusRef = useRef<HTMLElement | null>(null);

  const isAuthenticated = status === "authenticated" && me !== null;

  useEffect(() => {
    setDrawerOpen(false);
  }, [pathname]);

  // The design workspace is canvas-first: give it the room by folding the sidebar.
  const onWorkspace = pathname.startsWith("/jobs/");
  useEffect(() => {
    setSidebarCollapsed(onWorkspace);
  }, [onWorkspace]);

  useEffect(() => {
    const dialog = drawerRef.current;
    if (!dialog) {
      return;
    }
    if (drawerOpen) {
      if (!dialog.hasAttribute("open")) {
        if (
          !previousDrawerFocusRef.current &&
          document.activeElement instanceof HTMLElement &&
          !dialog.contains(document.activeElement)
        ) {
          previousDrawerFocusRef.current = document.activeElement;
        }
        if (typeof dialog.showModal === "function") {
          dialog.showModal();
        } else {
          dialog.setAttribute("open", "");
        }
      }
    } else if (dialog.hasAttribute("open")) {
      if (typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
      }
      const previous = previousDrawerFocusRef.current;
      previousDrawerFocusRef.current = null;
      if (previous && previous.isConnected) {
        previous.focus();
      }
    }
  }, [drawerOpen]);

  useEffect(() => {
    const dialog = drawerRef.current;
    if (!dialog) {
      return;
    }
    const handleClose = () => setDrawerOpen(false);
    const handleCancel = (event: Event) => {
      event.preventDefault();
      setDrawerOpen(false);
    };
    dialog.addEventListener("close", handleClose);
    dialog.addEventListener("cancel", handleCancel);
    return () => {
      dialog.removeEventListener("close", handleClose);
      dialog.removeEventListener("cancel", handleCancel);
    };
  }, []);

  async function handleWorkspaceChange(nextOrgId: string) {
    if (!nextOrgId || nextOrgId === activeOrganization?.organization_id) {
      return;
    }
    setSwitching(true);
    try {
      await switchOrganization(nextOrgId);
    } finally {
      setSwitching(false);
    }
  }

  async function handleSignOut() {
    setDrawerOpen(false);
    await signOut();
    router.replace("/login");
  }

  const isNavActive = (matchPrefix: string) => {
    if (matchPrefix === "/") {
      return pathname === "/";
    }
    if (matchPrefix === "/designs") {
      return (
        pathname === "/designs" || pathname.startsWith("/designs/") || pathname.startsWith("/jobs/")
      );
    }
    return pathname === matchPrefix || pathname.startsWith(`${matchPrefix}/`);
  };

  const hasMultipleWorkspaces = (me?.memberships.length ?? 0) > 1;
  const canCreateDesign = hasPermission("project:create") && hasPermission("artwork:upload");
  const isWorkspacePage = pathname.startsWith("/jobs/");

  const canAccessSettings =
    hasPermission("org:settings:manage") ||
    hasPermission("member:manage") ||
    hasPermission("audit:view");

  const primaryNavItems: NavEntry[] = isAuthenticated
    ? [
        {
          href: "/dashboard",
          matchPrefix: "/dashboard",
          label: "Studio",
          hint: "Start a new design or pick up where you left off.",
          icon: <SparkleIcon className="h-4 w-4 shrink-0" />,
        },
        ...(hasPermission("project:view")
          ? [
              {
                href: "/designs",
                matchPrefix: "/designs",
                label: "Designs",
                hint: "Every design in this workspace, with its progress.",
                icon: <GridIcon className="h-4 w-4 shrink-0" />,
              },
              {
                href: "/projects",
                matchPrefix: "/projects",
                label: "Collections",
                hint: "Group designs by customer, season or order.",
                icon: <FolderIcon className="h-4 w-4 shrink-0" />,
              },
            ]
          : []),
        ...(canAccessSettings
          ? [
              {
                href: "/settings/organization",
                matchPrefix: "/settings",
                label: "Settings",
                hint: "Workspace details, team members and the activity log.",
                icon: <SettingsIcon className="h-4 w-4 shrink-0" />,
              },
            ]
          : []),
        // Workspaces only matter to people who belong to more than one.
        ...(hasMultipleWorkspaces
          ? [
              {
                href: "/workspaces/select",
                matchPrefix: "/workspaces",
                label: "Workspaces",
                hint: "Switch to another workspace you belong to.",
                icon: <BuildingIcon className="h-4 w-4 shrink-0" />,
              },
            ]
          : []),
      ]
    : [];

  const userMenuItems: DropdownMenuItem[] = isAuthenticated
    ? [
        ...(hasMultipleWorkspaces
          ? [
              {
                id: "workspaces",
                label: "Switch workspace",
                href: "/workspaces/select",
                icon: <BuildingIcon className="h-4 w-4 text-muted" />,
              },
            ]
          : []),
        ...(canAccessSettings
          ? [
              {
                id: "org-settings",
                label: "Organization settings",
                href: "/settings/organization",
                icon: <SettingsIcon className="h-4 w-4 text-muted" />,
              },
            ]
          : []),
        {
          id: "sign-out",
          label: "Sign out",
          tone: "danger",
          separatorBefore: true,
          icon: <LogOutIcon className="h-4 w-4" />,
          onSelect: () => {
            void handleSignOut();
          },
        },
      ]
    : [];

  if (!isAuthenticated) {
    return (
      <div className="flex min-h-screen flex-col bg-canvas">
        <header className="sticky top-0 z-20 border-b border-border bg-surface/95 backdrop-blur-sm">
          <div className="mx-auto flex min-h-[3.5rem] max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-2 sm:px-6">
            <Link
              href="/"
              className="inline-flex min-h-[44px] items-center gap-2.5 text-sm font-semibold tracking-tight text-ink sm:text-base"
            >
              <span
                aria-hidden="true"
                className="inline-flex h-7 w-7 items-center justify-center rounded bg-accent-solid text-xs font-bold text-white shadow-sm"
              >
                TS
              </span>
              <span>Textile Studio</span>
            </Link>

            <nav aria-label="Primary" className="flex items-center gap-1.5">
              <Link
                href="/"
                aria-current={isNavActive("/") ? "page" : undefined}
                className={cn(
                  "inline-flex min-h-[44px] items-center rounded-md px-3 text-sm font-medium transition-colors",
                  isNavActive("/")
                    ? "bg-accent-soft text-accent-text"
                    : "text-muted hover:bg-subtle hover:text-ink"
                )}
              >
                Overview
              </Link>
              <Link
                href="/login"
                aria-current={isNavActive("/login") ? "page" : undefined}
                className={cn(
                  "inline-flex min-h-[44px] items-center rounded-md px-3 text-sm font-medium transition-colors",
                  isNavActive("/login")
                    ? "bg-accent-soft text-accent-text"
                    : "text-muted hover:bg-subtle hover:text-ink"
                )}
              >
                Sign in
              </Link>
            </nav>
          </div>
        </header>

        <main id="main-content" className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6">
          {children}
        </main>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen bg-canvas">
      {/* Desktop collapsible sidebar */}
      <aside
        aria-label="Sidebar"
        className={cn(
          "sticky top-0 hidden h-screen shrink-0 flex-col border-r border-border-subtle bg-canvas transition-[width] duration-150 lg:flex",
          sidebarCollapsed ? "w-[4.25rem]" : "w-60"
        )}
      >
        <div className="flex h-14 items-center justify-between px-3">
          <Link
            href="/dashboard"
            className={cn(
              "inline-flex min-h-[44px] min-w-0 items-center gap-2.5 text-sm font-semibold tracking-tight text-ink",
              sidebarCollapsed && "mx-auto justify-center"
            )}
          >
            <span
              aria-hidden="true"
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded bg-accent-solid text-xs font-bold text-white shadow-sm"
            >
              TS
            </span>
            {!sidebarCollapsed && <span className="ts-truncate">Textile Studio</span>}
          </Link>
        </div>

        {canCreateDesign && (
          <div className="px-2.5 pb-2 pt-1">
            {sidebarCollapsed ? (
              <Link
                href="/dashboard"
                aria-label="New design"
                {...tip("Upload artwork and separate it into screens.", {
                  title: "New design",
                  side: "right",
                })}
                className="mx-auto flex h-11 w-11 items-center justify-center rounded-lg bg-accent-solid text-white shadow-sm hover:bg-accent-hover"
              >
                <PlusIcon className="h-4 w-4" />
              </Link>
            ) : (
              <Link
                href="/dashboard"
                {...tip("Upload artwork and separate it into screens.", { side: "right" })}
                className="flex min-h-[40px] items-center justify-center gap-2 rounded-lg bg-accent-solid px-3 text-sm font-medium text-white shadow-sm transition-colors hover:bg-accent-hover"
              >
                <PlusIcon className="h-4 w-4" />
                New design
              </Link>
            )}
          </div>
        )}

        <nav aria-label="Primary" className="flex-1 space-y-0.5 p-2.5">
          {primaryNavItems.map((item) => {
            const active = isNavActive(item.matchPrefix);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                aria-label={sidebarCollapsed ? item.label : undefined}
                {...tip(item.hint, {
                  title: sidebarCollapsed ? item.label : undefined,
                  side: "right",
                })}
                className={cn(
                  "flex min-h-[44px] items-center gap-2.5 rounded-lg px-2.5 text-sm font-medium transition-colors",
                  active
                    ? "bg-surface text-ink shadow-panel ring-1 ring-border-subtle"
                    : "text-ink-secondary hover:bg-subtle hover:text-ink",
                  sidebarCollapsed && "justify-center px-2"
                )}
              >
                {item.icon}
                {!sidebarCollapsed && <span className="ts-truncate">{item.label}</span>}
              </Link>
            );
          })}
        </nav>

        <div className="p-2">
          <Button
            variant="ghost"
            size="sm"
            fullWidth
            aria-expanded={!sidebarCollapsed}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            {...tip(
              sidebarCollapsed
                ? "Show the menu labels."
                : "Shrink the menu to icons for more room to work.",
              { title: sidebarCollapsed ? "Expand sidebar" : undefined, side: "right" }
            )}
            onClick={() => setSidebarCollapsed((prev) => !prev)}
            className="min-h-[44px] justify-center text-muted"
          >
            {sidebarCollapsed ? (
              <SidebarExpandIcon className="h-4 w-4" />
            ) : (
              <>
                <SidebarCollapseIcon className="h-4 w-4" />
                <span>Collapse sidebar</span>
              </>
            )}
          </Button>
        </div>
      </aside>

      {/* Mobile & tablet navigation drawer using native modal <dialog> */}
      <dialog
        ref={drawerRef}
        aria-modal="true"
        aria-label="Navigation drawer"
        onClick={(event) => {
          if (event.target === drawerRef.current) {
            setDrawerOpen(false);
          }
        }}
        className="ts-dialog m-0 h-full max-h-none w-[min(18.5rem,84vw)] max-w-none rounded-none border-r border-border bg-surface p-0 text-ink shadow-overlay"
      >
        {drawerOpen && (
          <div className="flex h-full flex-col">
            <div className="flex h-14 items-center justify-between border-b border-border-subtle px-4">
              <div className="flex items-center gap-2.5 text-sm font-semibold text-ink">
                <span
                  aria-hidden="true"
                  className="inline-flex h-7 w-7 items-center justify-center rounded bg-accent-solid text-xs font-bold text-white shadow-sm"
                >
                  TS
                </span>
                <span>Textile Studio</span>
              </div>
              <Button
                variant="ghost"
                size="icon"
                autoFocus
                aria-label="Close navigation menu"
                onClick={() => setDrawerOpen(false)}
              >
                <CloseIcon className="h-4 w-4" />
              </Button>
            </div>

            {activeOrganization && (
              <div className="border-b border-border-subtle bg-subtle px-4 py-3">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted">
                  Active Workspace
                </p>
                <p className="ts-truncate mt-0.5 text-sm font-semibold text-ink">
                  {activeOrganization.organization_name}
                </p>
                <Badge variant="neutral" className="mt-1">
                  {activeOrganization.role_name}
                </Badge>
              </div>
            )}

            <nav aria-label="Mobile navigation" className="flex-1 space-y-1 p-3">
              {primaryNavItems.map((item) => {
                const active = isNavActive(item.matchPrefix);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    onClick={() => setDrawerOpen(false)}
                    className={cn(
                      "flex min-h-[44px] items-center gap-2.5 rounded-lg px-3 text-sm font-medium",
                      active
                        ? "bg-accent-soft text-accent-text"
                        : "text-ink-secondary hover:bg-subtle hover:text-ink"
                    )}
                  >
                    {item.icon}
                    <span>{item.label}</span>
                  </Link>
                );
              })}
            </nav>

            <div className="border-t border-border-subtle p-3">
              <Button
                variant="danger"
                fullWidth
                leftIcon={<LogOutIcon className="h-4 w-4" />}
                onClick={() => void handleSignOut()}
              >
                Sign out
              </Button>
            </div>
          </div>
        )}
      </dialog>

      {/* Main viewport column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header
          className={cn(
            "sticky top-0 z-20 border-b border-border-subtle bg-canvas/85 backdrop-blur-md",
            isWorkspacePage && "lg:hidden"
          )}
        >
          <div className="flex min-h-[3.5rem] items-center justify-between gap-3 px-4 py-1.5 sm:px-6">
            <div className="flex min-w-0 items-center gap-2.5">
              <Button
                variant="outline"
                size="icon"
                aria-label="Open navigation menu"
                aria-expanded={drawerOpen}
                onClick={(event) => {
                  previousDrawerFocusRef.current = event.currentTarget;
                  setDrawerOpen(true);
                }}
                className="lg:hidden"
              >
                <MenuIcon className="h-4 w-4" />
              </Button>

              <Link
                href="/dashboard"
                className="inline-flex min-h-[44px] items-center gap-2 text-sm font-semibold text-ink lg:hidden"
              >
                <span
                  aria-hidden="true"
                  className="inline-flex h-7 w-7 items-center justify-center rounded bg-accent-solid text-xs font-bold text-white shadow-sm"
                >
                  TS
                </span>
                <span className="hidden sm:inline">Textile Studio</span>
              </Link>

              {activeOrganization ? (
                <div className="flex min-w-0 items-center gap-2">
                  {me.memberships.length > 1 ? (
                    <label className="flex min-w-0 items-center gap-2">
                      <span className="sr-only">Active workspace</span>
                      <select
                        aria-label="Active workspace"
                        value={activeOrganization.organization_id}
                        disabled={switching}
                        onChange={(e) => void handleWorkspaceChange(e.target.value)}
                        className="ts-select min-h-[44px] max-w-[13rem] rounded-md border border-border bg-surface px-2.5 text-sm font-medium text-ink sm:max-w-[17rem]"
                      >
                        {me.memberships.map((m) => (
                          <option key={m.organization_id} value={m.organization_id}>
                            {m.organization_name}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : (
                    <span className="ts-truncate max-w-[11rem] text-sm font-medium text-ink-secondary sm:max-w-[18rem]">
                      {activeOrganization.organization_name}
                    </span>
                  )}
                </div>
              ) : (
                <Badge variant="warning" dot>
                  No workspace active
                </Badge>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-2">
              <DropdownMenu
                triggerAriaLabel="User account menu"
                triggerLabel={
                  <span className="flex min-w-0 items-center gap-2">
                    <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent-text">
                      <UserIcon className="h-3.5 w-3.5" />
                    </span>
                    <span className="ts-truncate hidden max-w-[10rem] sm:inline">
                      {me.user.full_name}
                    </span>
                  </span>
                }
                header={
                  <div className="space-y-0.5">
                    <p className="ts-truncate font-semibold text-ink">{me.user.full_name}</p>
                    <p className="ts-truncate font-mono text-[11px] text-muted">{me.user.email}</p>
                    {activeOrganization && (
                      <p className="ts-truncate pt-0.5 text-[11px] text-ink-secondary">
                        {activeOrganization.organization_name} · {activeOrganization.role_name}
                      </p>
                    )}
                  </div>
                }
                items={userMenuItems}
              />
            </div>
          </div>
        </header>

        {isWorkspacePage ? (
          <main id="main-content" className="flex min-w-0 flex-1 flex-col">
            {children}
          </main>
        ) : (
          <main id="main-content" className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-8">
            {children}
          </main>
        )}
      </div>
    </div>
  );
}
