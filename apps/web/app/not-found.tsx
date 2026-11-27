import Link from "next/link";

export default function NotFoundPage() {
  return (
    <section className="rounded-lg border border-border bg-surface p-6 shadow-sm">
      <p className="font-mono text-xs font-semibold uppercase tracking-wider text-muted">404</p>
      <h1 className="mt-1 text-xl font-semibold text-ink">Page not found</h1>
      <p className="mt-2 text-sm text-muted">
        The requested route does not exist in this workspace foundation.
      </p>
      <div className="mt-5">
        <Link
          href="/"
          className="inline-flex min-h-[44px] items-center rounded-md bg-accent px-4 text-sm font-medium text-white hover:opacity-95"
        >
          Return to overview
        </Link>
      </div>
    </section>
  );
}
