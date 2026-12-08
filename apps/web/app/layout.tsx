import type { Metadata } from "next";
import type { ReactNode } from "react";

import { AppShell } from "@/components/app-shell";
import { HintLayer } from "@/components/ui/hint-layer";
import { ToastProvider } from "@/components/ui/toast";
import { AuthProvider } from "@/features/auth/auth-context";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Textile Studio", template: "%s · Textile Studio" },
  description: "B2B textile artwork colour separation, inspection, preflight, and export studio.",
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-canvas font-sans text-ink">
        <a
          href="#main-content"
          className="visually-hidden focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-accent-solid focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-white"
        >
          Skip to main content
        </a>

        <AuthProvider>
          <ToastProvider>
            <AppShell>{children}</AppShell>
            <HintLayer />
          </ToastProvider>
        </AuthProvider>
      </body>
    </html>
  );
}
