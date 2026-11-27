"use client";

import Link from "next/link";

export default function GlobalError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <section
      role="alert"
      className="rounded-lg border border-rose-200 bg-rose-50 p-6 text-rose-950"
    >
      <h1 className="text-lg font-semibold">Something went wrong</h1>
      <p className="mt-2 text-sm text-rose-900">
        The workspace encountered an unexpected client error. You can retry loading this view or
        return to the overview page.
      </p>
      <div className="mt-4 flex flex-wrap gap-3">
        <button
          type="button"
          onClick={reset}
          className="inline-flex min-h-[44px] items-center rounded-md bg-accent px-4 text-sm font-medium text-white hover:opacity-95"
        >
          Try again
        </button>
        <Link
          href="/"
          className="inline-flex min-h-[44px] items-center rounded-md border border-rose-300 bg-white px-4 text-sm font-medium text-rose-950 hover:bg-rose-100"
        >
          Return to overview
        </Link>
      </div>
    </section>
  );
}
