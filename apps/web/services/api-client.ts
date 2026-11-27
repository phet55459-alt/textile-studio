import { getPublicEnv } from "@/lib/env";
import type { ApiErrorEnvelope, HealthResponse } from "@/types/api";

/** Typed client error preserving structured backend error codes safely. */
export class ApiClientError extends Error {
  readonly statusCode: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(options: {
    message: string;
    statusCode: number;
    code: string;
    requestId?: string | null;
  }) {
    super(options.message);
    this.name = "ApiClientError";
    this.statusCode = options.statusCode;
    this.code = options.code;
    this.requestId = options.requestId ?? null;
  }
}

function isErrorEnvelope(payload: unknown): payload is ApiErrorEnvelope {
  if (typeof payload !== "object" || payload === null || !("error" in payload)) {
    return false;
  }
  const err = (payload as { error: unknown }).error;
  return (
    typeof err === "object" &&
    err !== null &&
    "code" in err &&
    "message" in err &&
    typeof (err as { code: unknown }).code === "string" &&
    typeof (err as { message: unknown }).message === "string"
  );
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const { apiBaseUrl } = getPublicEnv();
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = `${apiBaseUrl}${normalizedPath}`;

  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.headers ?? {}),
      },
      cache: "no-store",
    });
  } catch {
    throw new ApiClientError({
      message: "Unable to reach the Textile Studio API. Verify the backend server is running.",
      statusCode: 0,
      code: "NETWORK_ERROR",
    });
  }

  let parsedBody: unknown = null;
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    try {
      parsedBody = (await response.json()) as unknown;
    } catch {
      parsedBody = null;
    }
  }

  if (!response.ok) {
    if (isErrorEnvelope(parsedBody)) {
      throw new ApiClientError({
        message: parsedBody.error.message,
        statusCode: response.status,
        code: parsedBody.error.code,
        requestId: parsedBody.error.request_id ?? null,
      });
    }
    throw new ApiClientError({
      message: `API request failed with status ${response.status}.`,
      statusCode: response.status,
      code: `HTTP_${response.status}`,
    });
  }

  return parsedBody as T;
}

/** Query the FastAPI liveness endpoint. */
export async function getBackendHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/v1/health", { method: "GET", signal });
}
