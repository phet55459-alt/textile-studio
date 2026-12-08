import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = { title: "Create account" };

export default function Layout({ children }: Readonly<{ children: ReactNode }>) {
  return children;
}
