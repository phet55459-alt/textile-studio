/** Typed public environment configuration for the Textile Studio web client. */

export interface PublicEnv {
  apiBaseUrl: string;
  appEnv: string;
}

function normalizeUrl(rawUrl: string | undefined, fallback: string): string {
  const candidate = (rawUrl ?? "").trim() || fallback;
  return candidate.replace(/\/+$/, "");
}

export function getPublicEnv(): PublicEnv {
  return {
    apiBaseUrl: normalizeUrl(process.env.NEXT_PUBLIC_API_BASE_URL, "http://localhost:8000"),
    appEnv: (process.env.NEXT_PUBLIC_APP_ENV ?? "development").trim() || "development",
  };
}
