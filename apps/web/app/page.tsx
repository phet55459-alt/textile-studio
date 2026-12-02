import { HealthStatusCard } from "@/components/health-status-card";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { ButtonLink } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { getPublicEnv } from "@/lib/env";

const ROADMAP_MODULES = [
  {
    name: "Authentication & Workspace Isolation",
    phase: "Phase 3",
    status: "Active",
    variant: "success" as const,
    description: "Supabase/session auth, multi-organization membership, RBAC, and audit trail.",
  },
  {
    name: "Application Shell & Design System",
    phase: "Phase 4",
    status: "Active",
    variant: "success" as const,
    description:
      "Responsive sidebar shell, accessible primitives, confirmation dialogs, tables, and state patterns.",
  },
  {
    name: "Projects, Jobs & Source Intake",
    phase: "Phase 5",
    status: "Planned",
    variant: "neutral" as const,
    description:
      "PNG/JPEG signature verification, immutable source storage, and metadata inspection.",
  },
  {
    name: "Colour Analysis, Separation & Export",
    phase: "Planned",
    status: "Planned",
    variant: "neutral" as const,
    description:
      "Exact/quantized palettes, aligned plate masks, canvas editor, preflight, and production packages.",
  },
] as const;

export default function HomePage() {
  const { apiBaseUrl, appEnv } = getPublicEnv();

  return (
    <div className="space-y-5">
      <PageHeader
        title="Textile Studio Workspace"
        description="Multi-tenant B2B textile artwork preparation workspace. Sign in to access your organization dashboard, manage team roles, and navigate the prepress shell."
        meta={
          <>
            <Badge variant="neutral" monospace>
              env: {appEnv}
            </Badge>
            <Badge variant="neutral" monospace>
              api: {apiBaseUrl}
            </Badge>
          </>
        }
        actions={
          <>
            <ButtonLink href="/login" variant="primary">
              Sign in to workspace
            </ButtonLink>
            <ButtonLink href="/dashboard" variant="outline">
              Open dashboard
            </ButtonLink>
          </>
        }
      />

      <HealthStatusCard />

      <section aria-labelledby="roadmap-heading" className="space-y-3">
        <h2 id="roadmap-heading" className="text-sm font-semibold text-ink">
          Workspace Modules
        </h2>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {ROADMAP_MODULES.map((mod) => (
            <Card key={mod.name} as="article">
              <CardHeader
                headingLevel="h3"
                title={mod.name}
                actions={
                  <Badge variant={mod.variant} dot>
                    {mod.phase} · {mod.status}
                  </Badge>
                }
              />
              <CardContent compact>
                <p className="text-sm text-muted">{mod.description}</p>
              </CardContent>
            </Card>
          ))}
        </div>
      </section>
    </div>
  );
}
