import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "Textile Studio — Artwork Preparation Workspace",
  description: "B2B textile artwork colour separation, inspection, preflight, and export studio.",
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <body className="min-h-screen font-sans text-ink">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-accent focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-white"
        >
          Skip to main content
        </a>

        <header className="border-b border-border bg-surface">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
            <div className="flex items-center gap-3">
              <Link
                href="/"
                className="inline-flex min-h-[44px] items-center gap-2 text-base font-semibold tracking-tight text-ink"
              >
                <span
                  aria-hidden="true"
                  className="inline-flex h-7 w-7 items-center justify-center rounded bg-accent text-xs font-bold text-white"
                >
                  TS
                </span>
                <span>Textile Studio</span>
              </Link>
              <span className="rounded border border-border bg-slate-50 px-2 py-0.5 text-xs font-medium text-muted">
                Phase 1 Foundation
              </span>
            </div>

            <nav aria-label="Primary navigation" className="flex items-center gap-2">
              <Link
                href="/"
                className="inline-flex min-h-[44px] items-center rounded-md px-3 text-sm font-medium text-ink hover:bg-slate-100"
              >
                Overview
              </Link>
              <Link
                href="/dashboard"
                className="inline-flex min-h-[44px] items-center rounded-md px-3 text-sm font-medium text-muted hover:bg-slate-100 hover:text-ink"
              >
                Dashboard
              </Link>
              <Link
                href="/projects"
                className="inline-flex min-h-[44px] items-center rounded-md px-3 text-sm font-medium text-muted hover:bg-slate-100 hover:text-ink"
              >
                Projects
              </Link>
            </nav>
          </div>
        </header>

        <main id="main-content" className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
          {children}
        </main>
      </body>
    </html>
  );
}
