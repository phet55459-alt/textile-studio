import Link from "next/link";

export default function ProjectsPlaceholderPage() {
  return (
    <section className="rounded-lg border border-border bg-surface p-6 shadow-sm">
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-xl font-semibold text-ink">Projects &amp; Jobs</h1>
        <span className="rounded bg-slate-100 px-2.5 py-1 text-xs font-medium text-muted">
          Planned — Phase 3
        </span>
      </div>
      <p className="mt-3 max-w-2xl text-sm text-muted">
        Project creation, job listings, and immutable artwork intake are scheduled for Phase 3 after
        tenant isolation and RBAC are established in Phase 2.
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
