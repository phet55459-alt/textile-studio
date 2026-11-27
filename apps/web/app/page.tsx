import Link from "next/link";

import { HealthStatusCard } from "@/components/health-status-card";
import { getPublicEnv } from "@/lib/env";

const ROADMAP_MODULES = [
  {
    name: "Authentication & Workspace Isolation",
    phase: "Phase 2",
    status: "Planned",
    description: "Organization memberships, role-based access control, and audit logging.",
  },
  {
    name: "Projects, Jobs & Source Intake",
    phase: "Phase 3",
    status: "Planned",
    description:
      "PNG/JPEG signature verification, immutable source storage, and metadata inspection.",
  },
  {
    name: "Colour Analysis, Separation & Editor",
    phase: "Phases 4–6",
    status: "Planned",
    description: "Exact/quantized palettes, aligned plate masks, canvas editing, and undo/redo.",
  },
  {
    name: "Preflight, Revisions & Export",
    phase: "Phase 7",
    status: "Planned",
    description: "Structural quality checks, traceable revisions, and ZIP/manifest packages.",
  },
] as const;

export default function HomePage() {
  const { apiBaseUrl, appEnv } = getPublicEnv();

  return (
    <div className="space-y-6">
      <section className="rounded-lg border border-border bg-surface p-6 shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wider text-accent">
          Prepress Workspace Baseline
        </p>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-ink">
          Textile Studio Foundation
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-muted">
          Core web shell and API integration boundary for textile artwork preparation.
          Authentication, project management, artwork upload, and image-processing pipelines are
          intentionally deferred to their dedicated build phases.
        </p>

        <div className="mt-4 flex flex-wrap gap-3 text-xs text-muted">
          <span className="rounded border border-border bg-slate-50 px-2.5 py-1 font-mono">
            env: {appEnv}
          </span>
          <span className="rounded border border-border bg-slate-50 px-2.5 py-1 font-mono">
            api: {apiBaseUrl}
          </span>
        </div>
      </section>

      <HealthStatusCard />

      <section aria-labelledby="roadmap-heading" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 id="roadmap-heading" className="text-base font-semibold text-ink">
            Workspace Modules
          </h2>
          <Link
            href="/dashboard"
            className="inline-flex min-h-[44px] items-center text-sm font-medium text-accent hover:underline"
          >
            Inspect route placeholders
          </Link>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {ROADMAP_MODULES.map((mod) => (
            <div key={mod.name} className="rounded-lg border border-border bg-surface p-4">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-ink">{mod.name}</h3>
                <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-muted">
                  {mod.phase} · {mod.status}
                </span>
              </div>
              <p className="mt-2 text-sm text-muted">{mod.description}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
