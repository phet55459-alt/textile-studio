import { HealthStatusCard } from "@/components/health-status-card";
import { BlurText, DotGrid, ShinyText, SpotlightCard } from "@/components/react-bits";
import { Badge } from "@/components/ui/badge";
import { ButtonLink } from "@/components/ui/button";
import { CardContent, CardHeader } from "@/components/ui/card";
import { getPublicEnv } from "@/lib/env";

const ROADMAP_MODULES = [
  {
    name: "Authentication & Workspace Isolation",
    phase: "Identity",
    status: "Active",
    variant: "success" as const,
    description: "Supabase/session auth, multi-organization membership, RBAC, and audit trail.",
  },
  {
    name: "Application Shell & Design System",
    phase: "Studio UI",
    status: "Active",
    variant: "success" as const,
    description:
      "Dark industrial workspace shell, accessible primitives, confirmation dialogs, and responsive tables.",
  },
  {
    name: "Projects, Jobs & Source Intake",
    phase: "Intake",
    status: "Active",
    variant: "success" as const,
    description:
      "PNG/JPEG signature verification, immutable source storage, and DPI/ICC metadata inspection.",
  },
  {
    name: "Colour Analysis, Separation & Export",
    phase: "Prepress",
    status: "Active",
    variant: "success" as const,
    description:
      "Exact/quantized palettes, aligned plate masks, canvas pixel editor, preflight, and PSD/ZIP exports.",
  },
] as const;

export default function HomePage() {
  const { apiBaseUrl, appEnv } = getPublicEnv();

  return (
    <div className="space-y-6">
      <section
        aria-label="Workspace overview"
        className="relative isolate overflow-hidden rounded-lg border border-border bg-surface p-6 shadow-panel sm:p-8"
      >
        <DotGrid
          className="pointer-events-none absolute inset-0 -z-10"
          dotSize={3}
          gap={22}
          baseColor="#273449"
          activeColor="#3979D8"
          opacity={0.75}
          fade={0.35}
          mouseInteraction={true}
        />

        <div className="relative z-10 flex flex-col gap-5 lg:flex-row lg:items-end lg:justify-between">
          <div className="min-w-0 max-w-3xl space-y-2.5">
            <ShinyText
              trigger="hover"
              className="text-xs font-semibold uppercase tracking-widest"
            >
              Industrial Textile Prepress Studio
            </ShinyText>

            <BlurText
              as="h1"
              text="Textile Studio Workspace"
              trigger="load"
              delay={35}
              stepDuration={0.22}
              blur={4}
              distance={10}
              className="text-2xl font-semibold tracking-tight text-ink sm:text-3xl"
            />

            <p className="text-sm leading-relaxed text-ink-secondary sm:text-base">
              Multi-tenant B2B textile artwork preparation workspace. Inspect high-resolution
              intake metadata, refine spot-colour palettes, edit separated plate masks, and package
              layered deliverables cleanly.
            </p>

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <Badge variant="neutral" monospace>
                env: {appEnv}
              </Badge>
              <Badge variant="neutral" monospace>
                api: {apiBaseUrl || "/api/v1 (proxy)"}
              </Badge>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <ButtonLink href="/login" variant="primary">
              Sign in to workspace
            </ButtonLink>
            <ButtonLink href="/dashboard" variant="outline">
              Open dashboard
            </ButtonLink>
          </div>
        </div>
      </section>

      <HealthStatusCard />

      <section aria-labelledby="roadmap-heading" className="space-y-3">
        <h2 id="roadmap-heading" className="text-sm font-semibold text-ink">
          Workspace Modules
        </h2>

        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
          {ROADMAP_MODULES.map((mod) => (
            <SpotlightCard key={mod.name} spotlightColor="#3979D8" className="h-full">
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
            </SpotlightCard>
          ))}
        </div>
      </section>
    </div>
  );
}
