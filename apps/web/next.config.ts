import path from "node:path";

import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

function normalizeProxyTarget(rawTarget: string | undefined): string | null {
  const cleaned = (rawTarget ?? "").trim().replace(/\/+$/, "");
  if (!cleaned) {
    return null;
  }
  return cleaned.endsWith("/api/v1") ? cleaned.slice(0, -"/api/v1".length) : cleaned;
}

/** Keep `next dev` cache isolated from `next build` so verification builds cannot break live dev servers. */
export default function createNextConfig(phase: string): NextConfig {
  const proxyTarget = normalizeProxyTarget(process.env.API_PROXY_TARGET);

  return {
    distDir: phase === PHASE_DEVELOPMENT_SERVER ? ".next-dev" : ".next",
    reactStrictMode: true,
    poweredByHeader: false,
    outputFileTracingRoot: path.join(__dirname, "../.."),
    ...(proxyTarget ? { experimental: { proxyTimeout: 300_000 } } : {}),
    async rewrites() {
      if (!proxyTarget) {
        return [];
      }
      return [
        {
          source: "/api/v1/:path*",
          destination: `${proxyTarget}/api/v1/:path*`,
        },
      ];
    },
    async headers() {
      return [
        {
          source: "/(.*)",
          headers: [
            { key: "X-Content-Type-Options", value: "nosniff" },
            { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
            { key: "X-Frame-Options", value: "DENY" },
            {
              key: "Permissions-Policy",
              value: "camera=(), microphone=(), geolocation=()",
            },
          ],
        },
      ];
    },
  };
}
