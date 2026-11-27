import Link from "next/link";

export default function DashboardPlaceholderPage() {
  return (
    <section className="rounded-lg border border-border bg-surface p-6 shadow-sm">
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-xl font-semibold text-ink">Dashboard</h1>
        <span className="rounded bg-slate-100 px-2.5 py-1 text-xs font-medium text-muted">
          Planned — Phase 2 / Phase 3
        </span>
      </div>
      <p className="mt-3 max-w-2xl text-sm text-muted">
        This route verifies Next.js App Router navigation in the Phase 1 foundation. Authenticated
        organization workspaces and recent jobs will be enabled in Phases 2 and 3.
      </p>
      <div className="mt-5">
        <Link
          href="/"
          className="inline-flex min-h-[44px] items-center rounded-md border border-border px-4 text-sm font-medium text-ink hover:bg-slate-50"
        >
          Back to overview
        </Link>
      </div>
    </section>
  );
}
