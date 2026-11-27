/** Shared API response and structured error types. */

export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
  environment: string;
  timestamp: string;
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  request_id?: string | null;
  details?: unknown;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}
