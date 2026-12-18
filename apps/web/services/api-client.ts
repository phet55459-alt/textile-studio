import { getPublicEnv } from "@/lib/env";
import type {
  ActivityEventItem,
  ApiErrorDetail,
  ApiErrorEnvelope,
  AssigneeOption,
  AuthActionResponse,
  AuthPublicConfig,
  AuditEventItem,
  CreateExportPayload,
  CurrentUserResponse,
  DashboardSummary,
  EditHistoryState,
  ExportDownloadLinkItem,
  ExportRecordItem,
  ExportSizePreview,
  HealthResponse,
  InvitationCreateResponse,
  InvitationPreview,
  InvitationSummary,
  JobAnalysisState,
  JobDetail,
  JobExportState,
  JobRevisionsState,
  JobSeparationState,
  JobProgress,
  JobSortOption,
  JobStatus,
  MembershipSummary,
  MorphologyPreviewResponse,
  OrgRole,
  OrganizationDetail,
  OrganizationMemberDetail,
  PaginatedAuditEvents,
  PaginatedJobs,
  PaginatedProjects,
  PaletteDetail,
  PalettePlateInventoryItem,
  PixelSampleItem,
  PlateEditApplyPayload,
  PlateViewMode,
  PreflightReportItem,
  ProcessingRunItem,
  ProjectDetail,
  ProjectSortOption,
  ProjectStatus,
  ProjectSummary,
  RegisterResponse,
  ResendConfirmationResponse,
  RevisionDetailResponse,
  RevisionRestorePayload,
  RevisionRestoreResponse,
  SelectRegionResponse,
  SeparationMatchingRule,
  SeparationSetDetail,
  UploadConfig,
  WorkflowType,
  WorkspaceOverview,
} from "@/types/api";
import type { AnalysisMode, ExtractionStrategy } from "@/types/api";

/** Typed client error preserving structured backend error codes safely. */
export class ApiClientError extends Error {
  readonly statusCode: number;
  public readonly code: string;
  public readonly requestId: string | null;
  public readonly retryAfterSeconds: number | null;

  constructor(options: {
    message: string;
    statusCode: number;
    code: string;
    requestId?: string | null;
    retryAfterSeconds?: number | null;
  }) {
    super(options.message);
    this.name = "ApiClientError";
    this.statusCode = options.statusCode;
    this.code = options.code;
    this.requestId = options.requestId ?? null;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
  }
}

export function classifyPollingError(err: unknown): { terminal: boolean; message: string } {
  if (err instanceof ApiClientError) {
    if (err.statusCode === 401) {
      return { terminal: true, message: "Your session has expired. Sign in again." };
    }
    if (err.statusCode === 403) {
      return {
        terminal: true,
        message: "You do not have permission to view this operation.",
      };
    }
    if (err.statusCode === 404) {
      return { terminal: true, message: "This operation record could not be found." };
    }
    if (err.statusCode >= 500 || err.statusCode === 0) {
      return {
        terminal: false,
        message:
          "The processing service is temporarily unavailable (gateway/server error). Check status or retry.",
      };
    }
    return { terminal: true, message: err.message };
  }
  return {
    terminal: false,
    message: "Unable to reach the processing service. Check your connection and retry.",
  };
}

type SessionExpiredListener = () => void;

let onSessionExpiredListener: SessionExpiredListener | null = null;
let refreshInFlight: Promise<AuthActionResponse | null> | null = null;
let inMemorySessionExpiryMs: number | null = null;
const SESSION_EXPIRY_STORAGE_KEY = "ts_session_exp_ms";

export function registerSessionExpiredHandler(handler: SessionExpiredListener | null): void {
  onSessionExpiredListener = handler;
}

export function hasCsrfCookie(): boolean {
  return readCookie("ts_csrf") !== null;
}

export function getRecordedSessionExpiryMs(): number | null {
  if (inMemorySessionExpiryMs !== null) {
    return inMemorySessionExpiryMs;
  }
  if (typeof window === "undefined") {
    return null;
  }
  try {
    const storage = window.localStorage;
    if (!storage || typeof storage.getItem !== "function") {
      return null;
    }
    const raw = storage.getItem(SESSION_EXPIRY_STORAGE_KEY);
    if (!raw) {
      return null;
    }
    const parsed = Number(raw);
    if (Number.isFinite(parsed) && parsed > 0) {
      inMemorySessionExpiryMs = parsed;
      return parsed;
    }
    return null;
  } catch {
    return null;
  }
}

export function recordSessionExpiresAt(isoTimestamp: string | null | undefined): number | null {
  const parsed = isoTimestamp ? Date.parse(isoTimestamp) : Number.NaN;
  const expiryMs = Number.isFinite(parsed) && parsed > 0 ? parsed : null;
  if (expiryMs !== null) {
    inMemorySessionExpiryMs = expiryMs;
  }
  if (typeof window !== "undefined" && expiryMs !== null) {
    try {
      const storage = window.localStorage;
      if (storage && typeof storage.setItem === "function") {
        storage.setItem(SESSION_EXPIRY_STORAGE_KEY, String(expiryMs));
      }
    } catch {
      // Ignore storage quota or restricted-mode errors cleanly.
    }
  }
  return expiryMs;
}

export function clearRecordedSessionExpiry(): void {
  inMemorySessionExpiryMs = null;
  if (typeof window === "undefined") {
    return;
  }
  try {
    const storage = window.localStorage;
    if (storage && typeof storage.removeItem === "function") {
      storage.removeItem(SESSION_EXPIRY_STORAGE_KEY);
    }
  } catch {
    // Ignore storage cleanup errors cleanly.
  }
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined" || !document.cookie) {
    return null;
  }
  const parts = document.cookie.split(";");
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(`${name}=`)) {
      return decodeURIComponent(trimmed.slice(name.length + 1));
    }
  }
  return null;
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

function isMutationMethod(method: string | undefined): boolean {
  const upper = (method ?? "GET").toUpperCase();
  return upper === "POST" || upper === "PUT" || upper === "PATCH" || upper === "DELETE";
}

export async function refreshAuthSession(): Promise<AuthActionResponse | null> {
  if (refreshInFlight) {
    return refreshInFlight;
  }
  refreshInFlight = (async () => {
    const { apiBaseUrl } = getPublicEnv();
    const csrf = readCookie("ts_csrf");
    try {
      const resp = await fetch(`${apiBaseUrl}/api/v1/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers: {
          Accept: "application/json",
          ...(csrf ? { "X-CSRF-Token": csrf } : {}),
        },
        cache: "no-store",
      });
      if (!resp.ok) {
        if (resp.status === 401 || resp.status === 403) {
          clearRecordedSessionExpiry();
        }
        return null;
      }
      const data = (await resp.json().catch(() => null)) as AuthActionResponse | null;
      if (data?.session_expires_at) {
        recordSessionExpiresAt(data.session_expires_at);
      } else {
        recordSessionExpiresAt(new Date(Date.now() + 25 * 60_000).toISOString());
      }
      return data ?? ({ authenticated: true } as AuthActionResponse);
    } catch {
      return null;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

async function tryRefreshSession(): Promise<boolean> {
  const result = await refreshAuthSession();
  return result !== null;
}

async function requestJson<T>(path: string, init?: RequestInit, allowRefresh = true): Promise<T> {
  const { apiBaseUrl } = getPublicEnv();
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const url = `${apiBaseUrl}${normalizedPath}`;
  const csrfToken = isMutationMethod(init?.method) ? readCookie("ts_csrf") : null;

  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      credentials: "include",
      headers: {
        Accept: "application/json",
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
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

  let attemptedRefresh = false;
  if (
    response.status === 401 &&
    allowRefresh &&
    !normalizedPath.startsWith("/api/v1/auth/") &&
    hasCsrfCookie()
  ) {
    const refreshed = await tryRefreshSession();
    if (refreshed) {
      return requestJson<T>(path, init, false);
    }
    attemptedRefresh = true;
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
    const envelopeError = isErrorEnvelope(parsedBody) ? parsedBody.error : null;
    if (response.status === 401) {
      clearRecordedSessionExpiry();
      const errCode = envelopeError?.code ?? `HTTP_${response.status}`;
      const isExplicitSessionExpiry =
        errCode === "SESSION_EXPIRED" || errCode === "SESSION_REVOKED";
      if (
        attemptedRefresh &&
        (isExplicitSessionExpiry || normalizedPath !== "/api/v1/me")
      ) {
        onSessionExpiredListener?.();
      }
    }
    const rawRetryAfter = response.headers.get("Retry-After");
    let retryAfterSeconds: number | null = null;
    if (rawRetryAfter) {
      const parsed = Number.parseInt(rawRetryAfter.trim(), 10);
      if (Number.isFinite(parsed) && parsed > 0) {
        retryAfterSeconds = parsed;
      }
    }
    if (retryAfterSeconds === null && envelopeError?.details && typeof envelopeError.details === "object" && !Array.isArray(envelopeError.details)) {
      const rawDetailRetry = (envelopeError.details as Record<string, unknown>).retry_after_seconds;
      if (typeof rawDetailRetry === "number" && Number.isFinite(rawDetailRetry) && rawDetailRetry > 0) {
        retryAfterSeconds = Math.ceil(rawDetailRetry);
      }
    }
    if (envelopeError) {
      throw new ApiClientError({
        message: envelopeError.message,
        statusCode: response.status,
        code: envelopeError.code,
        requestId: envelopeError.request_id ?? null,
        retryAfterSeconds,
      });
    }
    throw new ApiClientError({
      message: `API request failed with status ${response.status}.`,
      statusCode: response.status,
      code: `HTTP_${response.status}`,
      retryAfterSeconds,
    });
  }

  return parsedBody as T;
}

export async function getBackendHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/v1/health", { method: "GET", signal }, false);
}

export async function getAuthConfig(): Promise<AuthPublicConfig> {
  return requestJson<AuthPublicConfig>("/api/v1/auth/config", { method: "GET" }, false);
}

export async function login(payload: {
  email: string;
  password: string;
}): Promise<AuthActionResponse> {
  const res = await requestJson<AuthActionResponse>(
    "/api/v1/auth/login",
    { method: "POST", body: JSON.stringify(payload) },
    false
  );
  recordSessionExpiresAt(res.session_expires_at);
  return res;
}

export async function register(payload: {
  email: string;
  full_name: string;
  password: string;
  organization_name?: string;
}): Promise<RegisterResponse> {
  const res = await requestJson<RegisterResponse>(
    "/api/v1/auth/register",
    { method: "POST", body: JSON.stringify(payload) },
    false
  );
  if (res.authenticated) {
    recordSessionExpiresAt(new Date(Date.now() + 25 * 60_000).toISOString());
  }
  return res;
}

export async function resendConfirmationEmail(payload: {
  email: string;
}): Promise<ResendConfirmationResponse> {
  return requestJson<ResendConfirmationResponse>(
    "/api/v1/auth/resend-confirmation",
    { method: "POST", body: JSON.stringify(payload) },
    false
  );
}

export async function logout(): Promise<{ status: string }> {
  try {
    return await requestJson<{ status: string }>("/api/v1/auth/logout", { method: "POST" }, false);
  } finally {
    clearRecordedSessionExpiry();
  }
}

export async function getMe(): Promise<CurrentUserResponse> {
  return requestJson<CurrentUserResponse>("/api/v1/me", { method: "GET" }, true);
}

export async function listOrganizations(): Promise<MembershipSummary[]> {
  return requestJson<MembershipSummary[]>("/api/v1/organizations", { method: "GET" });
}

export async function createOrganization(payload: {
  name: string;
  slug?: string;
}): Promise<CurrentUserResponse> {
  return requestJson<CurrentUserResponse>("/api/v1/organizations", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function selectOrganization(organizationId: string): Promise<CurrentUserResponse> {
  return requestJson<CurrentUserResponse>("/api/v1/organizations/select", {
    method: "POST",
    body: JSON.stringify({ organization_id: organizationId }),
  });
}

export async function getWorkspaceOverview(organizationId: string): Promise<WorkspaceOverview> {
  return requestJson<WorkspaceOverview>(`/api/v1/organizations/${organizationId}/overview`, {
    method: "GET",
  });
}

export async function getOrganizationSettings(organizationId: string): Promise<OrganizationDetail> {
  return requestJson<OrganizationDetail>(`/api/v1/organizations/${organizationId}/settings`, {
    method: "GET",
  });
}

export async function updateOrganizationSettings(
  organizationId: string,
  payload: {
    name?: string;
    settings_json?: {
      allow_self_approval: boolean;
      ai_training_opt_in: boolean;
      default_timezone?: string;
      workspace_notes?: string | null;
    };
  }
): Promise<OrganizationDetail> {
  return requestJson<OrganizationDetail>(`/api/v1/organizations/${organizationId}/settings`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function listOrganizationMembers(
  organizationId: string
): Promise<OrganizationMemberDetail[]> {
  return requestJson<OrganizationMemberDetail[]>(
    `/api/v1/organizations/${organizationId}/members`,
    { method: "GET" }
  );
}

export async function updateMemberRole(
  organizationId: string,
  membershipId: string,
  roleKey: OrgRole
): Promise<OrganizationMemberDetail> {
  return requestJson<OrganizationMemberDetail>(
    `/api/v1/organizations/${organizationId}/members/${membershipId}`,
    {
      method: "PATCH",
      body: JSON.stringify({ role_key: roleKey }),
    }
  );
}

export async function removeOrganizationMember(
  organizationId: string,
  membershipId: string
): Promise<{ status: string }> {
  return requestJson<{ status: string }>(
    `/api/v1/organizations/${organizationId}/members/${membershipId}`,
    { method: "DELETE" }
  );
}

export async function listInvitations(organizationId: string): Promise<InvitationSummary[]> {
  return requestJson<InvitationSummary[]>(`/api/v1/organizations/${organizationId}/invitations`, {
    method: "GET",
  });
}

export async function createInvitation(
  organizationId: string,
  payload: { email: string; role_key: OrgRole }
): Promise<InvitationCreateResponse> {
  return requestJson<InvitationCreateResponse>(
    `/api/v1/organizations/${organizationId}/invitations`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function revokeInvitation(
  organizationId: string,
  invitationId: string
): Promise<{ status: string }> {
  return requestJson<{ status: string }>(
    `/api/v1/organizations/${organizationId}/invitations/${invitationId}`,
    { method: "DELETE" }
  );
}

export async function previewInvitation(token: string): Promise<InvitationPreview> {
  const qs = new URLSearchParams({ token }).toString();
  return requestJson<InvitationPreview>(
    `/api/v1/invitations/preview?${qs}`,
    { method: "GET" },
    false
  );
}

export async function acceptInvitation(token: string): Promise<CurrentUserResponse> {
  return requestJson<CurrentUserResponse>("/api/v1/invitations/accept", {
    method: "POST",
    body: JSON.stringify({ token }),
  });
}

export async function listAuditEvents(organizationId: string): Promise<AuditEventItem[]> {
  return requestJson<AuditEventItem[]>(`/api/v1/organizations/${organizationId}/audit-events`, {
    method: "GET",
  });
}

export async function queryAuditEvents(
  organizationId: string,
  params?: {
    action?: string;
    outcome?: string;
    entity_type?: string;
    actor_user_id?: string;
    date_from?: string;
    date_to?: string;
    q?: string;
    page?: number;
    page_size?: number;
  }
): Promise<PaginatedAuditEvents> {
  const sp = new URLSearchParams();
  if (params?.action) {
    sp.set("action", params.action);
  }
  if (params?.outcome) {
    sp.set("outcome", params.outcome);
  }
  if (params?.entity_type) {
    sp.set("entity_type", params.entity_type);
  }
  if (params?.actor_user_id) {
    sp.set("actor_user_id", params.actor_user_id);
  }
  if (params?.date_from) {
    sp.set("date_from", params.date_from);
  }
  if (params?.date_to) {
    sp.set("date_to", params.date_to);
  }
  if (params?.q && params.q.trim()) {
    sp.set("q", params.q.trim());
  }
  if (params?.page) {
    sp.set("page", String(params.page));
  }
  if (params?.page_size) {
    sp.set("page_size", String(params.page_size));
  }
  const qs = sp.toString();
  return requestJson<PaginatedAuditEvents>(
    `/api/v1/organizations/${organizationId}/audit-logs${qs ? `?${qs}` : ""}`,
    { method: "GET" }
  );
}

export async function getDashboardSummary(organizationId: string): Promise<DashboardSummary> {
  return requestJson<DashboardSummary>(`/api/v1/organizations/${organizationId}/dashboard`, {
    method: "GET",
  });
}

export async function listAssignees(organizationId: string): Promise<AssigneeOption[]> {
  return requestJson<AssigneeOption[]>(`/api/v1/organizations/${organizationId}/assignees`, {
    method: "GET",
  });
}

export async function listProjects(
  organizationId: string,
  params?: {
    q?: string;
    status?: ProjectStatus | "";
    sort?: ProjectSortOption;
    page?: number;
    page_size?: number;
  }
): Promise<PaginatedProjects> {
  const sp = new URLSearchParams();
  if (params?.q && params.q.trim()) {
    sp.set("q", params.q.trim());
  }
  if (params?.status) {
    sp.set("status", params.status);
  }
  if (params?.sort) {
    sp.set("sort", params.sort);
  }
  if (params?.page) {
    sp.set("page", String(params.page));
  }
  if (params?.page_size) {
    sp.set("page_size", String(params.page_size));
  }
  const qs = sp.toString();
  return requestJson<PaginatedProjects>(
    `/api/v1/organizations/${organizationId}/projects${qs ? `?${qs}` : ""}`,
    { method: "GET" }
  );
}

export async function createProject(
  organizationId: string,
  payload: {
    name: string;
    customer_reference?: string | null;
    description?: string | null;
  }
): Promise<ProjectSummary> {
  return requestJson<ProjectSummary>(`/api/v1/organizations/${organizationId}/projects`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getProject(
  organizationId: string,
  projectId: string
): Promise<ProjectDetail> {
  return requestJson<ProjectDetail>(
    `/api/v1/organizations/${organizationId}/projects/${projectId}`,
    { method: "GET" }
  );
}

export async function updateProject(
  organizationId: string,
  projectId: string,
  payload: {
    name?: string;
    customer_reference?: string | null;
    description?: string | null;
    status?: ProjectStatus;
  }
): Promise<ProjectSummary> {
  return requestJson<ProjectSummary>(
    `/api/v1/organizations/${organizationId}/projects/${projectId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export async function deleteProject(
  organizationId: string,
  projectId: string
): Promise<{ status: string }> {
  return requestJson<{ status: string }>(
    `/api/v1/organizations/${organizationId}/projects/${projectId}`,
    { method: "DELETE" }
  );
}

export async function listProjectActivity(
  organizationId: string,
  projectId: string,
  limit = 30
): Promise<ActivityEventItem[]> {
  return requestJson<ActivityEventItem[]>(
    `/api/v1/organizations/${organizationId}/projects/${projectId}/activity?limit=${limit}`,
    { method: "GET" }
  );
}

export async function listJobs(
  organizationId: string,
  params?: {
    project_id?: string;
    q?: string;
    status?: JobStatus | "";
    /** Studio progress stages to include (any of them). */
    progress?: readonly JobProgress[];
    sort?: JobSortOption;
    page?: number;
    page_size?: number;
  }
): Promise<PaginatedJobs> {
  const sp = new URLSearchParams();
  if (params?.project_id) {
    sp.set("project_id", params.project_id);
  }
  if (params?.q && params.q.trim()) {
    sp.set("q", params.q.trim());
  }
  if (params?.status) {
    sp.set("status", params.status);
  }
  for (const stage of params?.progress ?? []) {
    sp.append("progress", stage);
  }
  if (params?.sort) {
    sp.set("sort", params.sort);
  }
  if (params?.page) {
    sp.set("page", String(params.page));
  }
  if (params?.page_size) {
    sp.set("page_size", String(params.page_size));
  }
  const qs = sp.toString();
  return requestJson<PaginatedJobs>(
    `/api/v1/organizations/${organizationId}/jobs${qs ? `?${qs}` : ""}`,
    { method: "GET" }
  );
}

export async function createJobInProject(
  organizationId: string,
  projectId: string,
  payload: {
    name: string;
    customer_reference?: string | null;
    workflow_type?: WorkflowType;
    notes?: string | null;
    assigned_to_id?: string | null;
  }
): Promise<JobDetail> {
  return requestJson<JobDetail>(
    `/api/v1/organizations/${organizationId}/projects/${projectId}/jobs`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function getJob(organizationId: string, jobId: string): Promise<JobDetail> {
  return requestJson<JobDetail>(`/api/v1/organizations/${organizationId}/jobs/${jobId}`, {
    method: "GET",
  });
}

export async function updateJob(
  organizationId: string,
  jobId: string,
  payload: {
    name?: string;
    customer_reference?: string | null;
    workflow_type?: WorkflowType;
    notes?: string | null;
    assigned_to_id?: string | null;
    status?: JobStatus;
    status_reason?: string | null;
  }
): Promise<JobDetail> {
  return requestJson<JobDetail>(`/api/v1/organizations/${organizationId}/jobs/${jobId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteJob(
  organizationId: string,
  jobId: string
): Promise<{ status: string }> {
  return requestJson<{ status: string }>(`/api/v1/organizations/${organizationId}/jobs/${jobId}`, {
    method: "DELETE",
  });
}

export async function listJobActivity(
  organizationId: string,
  jobId: string,
  limit = 30
): Promise<ActivityEventItem[]> {
  return requestJson<ActivityEventItem[]>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/activity?limit=${limit}`,
    { method: "GET" }
  );
}

export async function getUploadConfig(): Promise<UploadConfig> {
  return requestJson<UploadConfig>("/api/v1/artwork/config", { method: "GET" });
}

export function getAssetPreviewUrl(organizationId: string, jobId: string, assetId: string): string {
  const { apiBaseUrl } = getPublicEnv();
  return `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/assets/${assetId}/preview`;
}

export function getAssetDownloadUrl(
  organizationId: string,
  jobId: string,
  assetId: string
): string {
  const { apiBaseUrl } = getPublicEnv();
  return `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/assets/${assetId}/download`;
}

export async function fetchAuthorizedAssetBlobUrl(
  assetStreamUrl: string,
  signal?: AbortSignal
): Promise<string> {
  const fetchBlob = async () =>
    fetch(assetStreamUrl, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      signal,
    });

  let resp = await fetchBlob();
  if (resp.status === 401) {
    const refreshed = await tryRefreshSession();
    if (refreshed) {
      resp = await fetchBlob();
    } else {
      onSessionExpiredListener?.();
    }
  }
  if (!resp.ok) {
    let parsedError: ApiErrorDetail = {
      code: "PREVIEW_LOAD_FAILED",
      message: `Unable to load artwork preview (status ${resp.status}).`,
    };
    try {
      const payload = (await resp.json()) as unknown;
      if (isErrorEnvelope(payload)) {
        parsedError = payload.error;
      }
    } catch {
      // Ignore non-JSON error body
    }
    throw new ApiClientError({
      message: parsedError.message,
      code: parsedError.code,
      statusCode: resp.status,
      requestId: parsedError.request_id,
    });
  }
  const blob = await resp.blob();
  return URL.createObjectURL(blob);
}

export interface ArtworkUploadOptions {
  organizationId: string;
  jobId: string;
  file: File;
  replace?: boolean;
  onProgress?: (percent: number | null) => void;
  signal?: AbortSignal;
}

function sendMultipartXhr(
  url: string,
  file: File,
  onProgress?: (percent: number | null) => void,
  signal?: AbortSignal
): Promise<{ status: number; responseText: string }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url, true);
    xhr.withCredentials = true;
    xhr.setRequestHeader("Accept", "application/json");
    const csrf = readCookie("ts_csrf");
    if (csrf) {
      xhr.setRequestHeader("X-CSRF-Token", csrf);
    }

    const onAbort = () => {
      xhr.abort();
    };
    if (signal?.aborted) {
      reject(
        new ApiClientError({
          message: "Upload cancelled.",
          code: "UPLOAD_CANCELLED",
          statusCode: 0,
        })
      );
      return;
    }
    signal?.addEventListener("abort", onAbort, { once: true });

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        const pct = Math.min(99, Math.round((event.loaded / event.total) * 100));
        onProgress?.(pct);
      } else {
        onProgress?.(null);
      }
    };

    xhr.onload = () => {
      signal?.removeEventListener("abort", onAbort);
      resolve({ status: xhr.status, responseText: xhr.responseText });
    };
    xhr.onerror = () => {
      signal?.removeEventListener("abort", onAbort);
      reject(
        new ApiClientError({
          message: "Upload failed due to a network error. Verify API connectivity and retry.",
          code: "NETWORK_ERROR",
          statusCode: 0,
        })
      );
    };
    xhr.onabort = () => {
      signal?.removeEventListener("abort", onAbort);
      reject(
        new ApiClientError({
          message: "Upload cancelled.",
          code: "UPLOAD_CANCELLED",
          statusCode: 0,
        })
      );
    };

    const formData = new FormData();
    formData.append("file", file);
    xhr.send(formData);
  });
}

export async function uploadArtworkWithProgress({
  organizationId,
  jobId,
  file,
  replace = false,
  onProgress,
  signal,
}: ArtworkUploadOptions): Promise<JobDetail> {
  const { apiBaseUrl } = getPublicEnv();
  const qs = replace ? "?replace=true" : "";
  const url = `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/artwork${qs}`;

  let result = await sendMultipartXhr(url, file, onProgress, signal);
  if (result.status === 401) {
    const refreshed = await tryRefreshSession();
    if (refreshed) {
      result = await sendMultipartXhr(url, file, onProgress, signal);
    } else {
      onSessionExpiredListener?.();
    }
  }

  let parsedBody: unknown = null;
  try {
    parsedBody = result.responseText ? (JSON.parse(result.responseText) as unknown) : null;
  } catch {
    parsedBody = null;
  }

  if (result.status < 200 || result.status >= 300) {
    if (isErrorEnvelope(parsedBody)) {
      throw new ApiClientError({
        message: parsedBody.error.message,
        code: parsedBody.error.code,
        statusCode: result.status,
        requestId: parsedBody.error.request_id,
      });
    }
    throw new ApiClientError({
      message: `Upload failed with status ${result.status}.`,
      code: "UPLOAD_FAILED",
      statusCode: result.status,
    });
  }

  onProgress?.(100);
  return parsedBody as JobDetail;
}

export async function retryAssetPreview(
  organizationId: string,
  jobId: string,
  assetId: string
): Promise<JobDetail> {
  return requestJson<JobDetail>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/assets/${assetId}/retry-preview`,
    { method: "POST" }
  );
}

export async function removeJobArtwork(
  organizationId: string,
  jobId: string,
  assetId: string
): Promise<JobDetail> {
  return requestJson<JobDetail>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/assets/${assetId}`,
    { method: "DELETE" }
  );
}

export interface StartJobAnalysisPayload {
  mode: AnalysisMode;
  target_colour_count?: number | null;
  strategy?: ExtractionStrategy;
  auto_colour_count?: boolean;
  source_asset_id?: string | null;
  ignore_transparent?: boolean;
  ignore_border_background?: boolean;
  respect_locked_colours?: boolean;
  palette_name?: string | null;
  revision_id?: string | null;
  idempotency_key?: string | null;
}

export async function getJobAnalysisState(
  organizationId: string,
  jobId: string
): Promise<JobAnalysisState> {
  return requestJson<JobAnalysisState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/analysis`
  );
}

export async function startJobAnalysis(
  organizationId: string,
  jobId: string,
  payload: StartJobAnalysisPayload
): Promise<ProcessingRunItem> {
  return requestJson<ProcessingRunItem>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/analysis`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function getProcessingRun(
  organizationId: string,
  runId: string
): Promise<ProcessingRunItem> {
  return requestJson<ProcessingRunItem>(
    `/api/v1/organizations/${organizationId}/processing-runs/${runId}`
  );
}

export async function retryProcessingRun(
  organizationId: string,
  runId: string
): Promise<ProcessingRunItem> {
  return requestJson<ProcessingRunItem>(
    `/api/v1/organizations/${organizationId}/processing-runs/${runId}/retry`,
    { method: "POST" }
  );
}

export async function updatePalette(
  organizationId: string,
  paletteId: string,
  payload: { name?: string; is_confirmed?: boolean }
): Promise<PaletteDetail> {
  return requestJson<PaletteDetail>(
    `/api/v1/organizations/${organizationId}/palettes/${paletteId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export async function updatePaletteEntry(
  organizationId: string,
  paletteId: string,
  entryId: string,
  payload: {
    display_name?: string;
    hex_value?: string;
    rgb_r?: number;
    rgb_g?: number;
    rgb_b?: number;
    is_selected?: boolean;
    is_locked?: boolean;
  }
): Promise<PaletteDetail> {
  return requestJson<PaletteDetail>(
    `/api/v1/organizations/${organizationId}/palettes/${paletteId}/entries/${entryId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export async function mergePaletteEntries(
  organizationId: string,
  paletteId: string,
  payload: {
    entry_ids: string[];
    target_entry_id?: string | null;
    display_name?: string | null;
    confirm: boolean;
  }
): Promise<PaletteDetail> {
  return requestJson<PaletteDetail>(
    `/api/v1/organizations/${organizationId}/palettes/${paletteId}/merge`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function reorderPaletteEntries(
  organizationId: string,
  paletteId: string,
  entryIds: string[]
): Promise<PaletteDetail> {
  return requestJson<PaletteDetail>(
    `/api/v1/organizations/${organizationId}/palettes/${paletteId}/reorder`,
    {
      method: "POST",
      body: JSON.stringify({ entry_ids: entryIds }),
    }
  );
}

export async function removePaletteEntry(
  organizationId: string,
  paletteId: string,
  entryId: string
): Promise<PaletteDetail> {
  return requestJson<PaletteDetail>(
    `/api/v1/organizations/${organizationId}/palettes/${paletteId}/entries/${entryId}?confirm=true`,
    { method: "DELETE" }
  );
}

export async function addPaletteEntry(
  organizationId: string,
  jobId: string,
  paletteId: string,
  payload: {
    hex_value: string;
    rgb_r?: number;
    rgb_g?: number;
    rgb_b?: number;
    display_name?: string | null;
    is_locked?: boolean;
  }
): Promise<PaletteDetail> {
  return requestJson<PaletteDetail>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/palettes/${paletteId}/entries`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function sampleArtworkPixel(
  organizationId: string,
  jobId: string,
  assetId: string,
  params: {
    x_norm: number;
    y_norm: number;
    palette_id?: string | null;
  }
): Promise<PixelSampleItem> {
  const qs = new URLSearchParams({
    x_norm: params.x_norm.toFixed(6),
    y_norm: params.y_norm.toFixed(6),
  });
  if (params.palette_id) {
    qs.set("palette_id", params.palette_id);
  }
  return requestJson<PixelSampleItem>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/assets/${assetId}/sample-pixel?${qs.toString()}`
  );
}

export async function getPalettePlateInventory(
  organizationId: string,
  jobId: string,
  paletteId: string,
  cleanupPx = 0,
  chokePx = 1
): Promise<PalettePlateInventoryItem> {
  const qs = new URLSearchParams({
    cleanup_px: String(cleanupPx),
    choke_px: String(chokePx),
  });
  return requestJson<PalettePlateInventoryItem>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/palettes/${paletteId}/plates?${qs.toString()}`
  );
}

export function getPaletteCompositePreviewUrl(
  organizationId: string,
  jobId: string,
  paletteId: string,
  cleanupPx = 0
): string {
  const { apiBaseUrl } = getPublicEnv();
  return `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/palettes/${paletteId}/composite-preview?cleanup_px=${cleanupPx}`;
}

export function getPalettePlateOverlayUrl(
  organizationId: string,
  jobId: string,
  paletteId: string,
  entryId: string | null,
  cleanupPx = 0,
  viewMode: PlateViewMode = "overlay",
  chokePx = 1,
  halftone = false,
  halftoneLpi = 45
): string {
  const { apiBaseUrl } = getPublicEnv();
  const qs = new URLSearchParams({
    cleanup_px: String(cleanupPx),
    view_mode: viewMode,
    choke_px: String(chokePx),
  });
  if (entryId) {
    qs.set("entry_id", entryId);
  }
  if (halftone) {
    qs.set("halftone", "true");
    qs.set("halftone_lpi", String(halftoneLpi));
  }
  return `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/palettes/${paletteId}/plate-preview?${qs.toString()}`;
}

export function getPalettePlateSvgUrl(
  organizationId: string,
  jobId: string,
  paletteId: string,
  entryId: string,
  cleanupPx = 0
): string {
  const { apiBaseUrl } = getPublicEnv();
  const qs = new URLSearchParams({
    entry_id: entryId,
    cleanup_px: String(cleanupPx),
  });
  return `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/palettes/${paletteId}/plate-svg?${qs.toString()}`;
}

export function getPaletteExportZipUrl(
  organizationId: string,
  jobId: string,
  paletteId: string,
  cleanupPx = 0,
  chokePx = 1
): string {
  const { apiBaseUrl } = getPublicEnv();
  const qs = new URLSearchParams({
    cleanup_px: String(cleanupPx),
    choke_px: String(chokePx),
    include_underbase: "true",
    include_vectors: "true",
  });
  return `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/palettes/${paletteId}/export-zip?${qs.toString()}`;
}

export async function fetchAuthorizedFileBlob(
  streamUrl: string,
  signal?: AbortSignal
): Promise<Blob> {
  const fetchBlob = async () =>
    fetch(streamUrl, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      signal,
    });

  let resp = await fetchBlob();
  if (resp.status === 401) {
    const refreshed = await tryRefreshSession();
    if (refreshed) {
      resp = await fetchBlob();
    } else {
      onSessionExpiredListener?.();
    }
  }
  if (!resp.ok) {
    throw new ApiClientError({
      message: `Unable to download file (status ${resp.status}).`,
      code: "DOWNLOAD_FAILED",
      statusCode: resp.status,
    });
  }
  return resp.blob();
}

export async function fetchPlateOverlayPreview(
  streamUrl: string,
  signal?: AbortSignal
): Promise<{ objectUrl: string; matchedPercent: number | null }> {
  const fetchBlob = async () =>
    fetch(streamUrl, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      signal,
    });

  let resp = await fetchBlob();
  if (resp.status === 401) {
    const refreshed = await tryRefreshSession();
    if (refreshed) {
      resp = await fetchBlob();
    } else {
      onSessionExpiredListener?.();
    }
  }
  if (!resp.ok) {
    throw new ApiClientError({
      message: `Unable to render plate overlay (status ${resp.status}).`,
      code: "PLATE_PREVIEW_FAILED",
      statusCode: resp.status,
    });
  }
  const rawPct = resp.headers.get("X-Plate-Matched-Percent");
  const parsedPct = rawPct !== null ? Number.parseFloat(rawPct) : Number.NaN;
  const blob = await resp.blob();
  return {
    objectUrl: URL.createObjectURL(blob),
    matchedPercent: Number.isFinite(parsedPct) ? parsedPct : null,
  };
}

export interface StartJobSeparationPayload {
  palette_id?: string | null;
  matching_rule?: SeparationMatchingRule | null;
  mask_representation?: "binary" | "grayscale" | null;
  min_speckle_px?: number | null;
  tolerance_delta_e?: number | null;
  ignore_transparent?: boolean | null;
  alpha_threshold?: number | null;
  /** Artwork cleanup before separation (null = automatic per file). */
  denoise?: "auto" | "off" | "light" | "medium" | "strong" | null;
  /** Rebuild JPEG colour detail from sharp lightness (null = automatic). */
  jpeg_repair?: "auto" | "on" | "off" | null;
  /** Edge smoothing strength 0..3 (1 = default). */
  smoothing?: number | null;
  /** Recover hairlines, outlines and small dots (default on). */
  detail_recovery?: boolean | null;
  /** Working resolution of the screens: auto (2-4x for web-size art) or 1-4. */
  processing_scale?: "auto" | 1 | 2 | 3 | 4 | null;
  idempotency_key?: string | null;
}

export async function getJobSeparationState(
  organizationId: string,
  jobId: string
): Promise<JobSeparationState> {
  return requestJson<JobSeparationState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separations`
  );
}

export async function startJobSeparation(
  organizationId: string,
  jobId: string,
  payload: StartJobSeparationPayload
): Promise<ProcessingRunItem> {
  return requestJson<ProcessingRunItem>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separations`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function cancelSeparationRun(
  organizationId: string,
  jobId: string,
  runId: string
): Promise<ProcessingRunItem> {
  return requestJson<ProcessingRunItem>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separations/runs/${runId}/cancel`,
    { method: "POST" }
  );
}

export async function retrySeparationRun(
  organizationId: string,
  jobId: string,
  runId: string
): Promise<ProcessingRunItem> {
  return requestJson<ProcessingRunItem>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separations/runs/${runId}/retry`,
    { method: "POST" }
  );
}

export async function getSeparationSetDetail(
  organizationId: string,
  jobId: string,
  separationSetId: string
): Promise<SeparationSetDetail> {
  return requestJson<SeparationSetDetail>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}`
  );
}

export async function updateSeparationPlate(
  organizationId: string,
  jobId: string,
  separationSetId: string,
  plateId: string,
  payload: { is_visible?: boolean; name?: string }
): Promise<SeparationSetDetail> {
  return requestJson<SeparationSetDetail>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/plates/${plateId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export function getSeparationCompositeUrl(
  organizationId: string,
  jobId: string,
  separationSetId: string,
  compositeAssetId?: string | null
): string {
  const { apiBaseUrl } = getPublicEnv();
  const suffix = compositeAssetId ? `?v=${encodeURIComponent(compositeAssetId)}` : "";
  return `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/composite${suffix}`;
}

export function getSeparationPlateMaskUrl(
  organizationId: string,
  jobId: string,
  separationSetId: string,
  plateId: string,
  previewMode: "mask" | "tinted" = "mask",
  maskAssetId?: string | null
): string {
  const { apiBaseUrl } = getPublicEnv();
  const suffix = maskAssetId ? `&v=${encodeURIComponent(maskAssetId)}` : "";
  return `${apiBaseUrl}/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/plates/${plateId}/mask?preview_mode=${previewMode}${suffix}`;
}

export async function getSeparationEditHistory(
  organizationId: string,
  jobId: string,
  separationSetId: string
): Promise<EditHistoryState> {
  return requestJson<EditHistoryState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/edits`
  );
}

export async function selectPlateConnectedRegion(
  organizationId: string,
  jobId: string,
  separationSetId: string,
  payload: {
    plate_id: string;
    seed_x: number;
    seed_y: number;
    connectivity?: 4 | 8;
  }
): Promise<SelectRegionResponse> {
  return requestJson<SelectRegionResponse>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/select-region`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function previewPlateMorphology(
  organizationId: string,
  jobId: string,
  separationSetId: string,
  payload: {
    plate_id: string;
    operation: "dilate" | "erode" | "open" | "close";
    radius_px: number;
  }
): Promise<MorphologyPreviewResponse> {
  return requestJson<MorphologyPreviewResponse>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/morphology-preview`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function applyPlateEdit(
  organizationId: string,
  jobId: string,
  separationSetId: string,
  payload: PlateEditApplyPayload
): Promise<EditHistoryState> {
  return requestJson<EditHistoryState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/edits`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function undoPlateEdit(
  organizationId: string,
  jobId: string,
  separationSetId: string
): Promise<EditHistoryState> {
  return requestJson<EditHistoryState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/edits/undo`,
    { method: "POST" }
  );
}

export async function redoPlateEdit(
  organizationId: string,
  jobId: string,
  separationSetId: string
): Promise<EditHistoryState> {
  return requestJson<EditHistoryState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/edits/redo`,
    { method: "POST" }
  );
}

export async function saveSeparationRevision(
  organizationId: string,
  jobId: string,
  separationSetId: string,
  payload: { notes?: string | null }
): Promise<EditHistoryState> {
  return requestJson<EditHistoryState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/save-revision`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function discardSeparationDraft(
  organizationId: string,
  jobId: string,
  separationSetId: string
): Promise<JobSeparationState> {
  return requestJson<JobSeparationState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/separation-sets/${separationSetId}/discard-draft`,
    { method: "POST" }
  );
}

export async function getJobExportState(
  organizationId: string,
  jobId: string
): Promise<JobExportState> {
  return requestJson<JobExportState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/exports`
  );
}

export async function getExportSizePreview(
  organizationId: string,
  jobId: string,
  params: {
    revision_id: string;
    export_format: string;
    source_dpi_override?: number | null;
    include_psd_layered?: boolean;
    include_psd_multichannel?: boolean;
    include_tiff_screens?: boolean;
    include_png_plates?: boolean;
  }
): Promise<ExportSizePreview> {
  const sp = new URLSearchParams({
    revision_id: params.revision_id,
    export_format: params.export_format,
  });
  if (params.source_dpi_override != null) {
    sp.set("source_dpi_override", String(params.source_dpi_override));
  }
  if (params.include_psd_layered) sp.set("include_psd_layered", "true");
  if (params.include_psd_multichannel) sp.set("include_psd_multichannel", "true");
  if (params.include_tiff_screens) sp.set("include_tiff_screens", "true");
  if (params.include_png_plates) sp.set("include_png_plates", "true");
  return requestJson<ExportSizePreview>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/exports/size-preview?${sp.toString()}`
  );
}

export async function runRevisionPreflight(
  organizationId: string,
  jobId: string,
  revisionId: string,
  payload?: {
    target_dpi?: number | null;
    check_repeat_seams?: boolean | null;
    screen_circumference_mm?: number | null;
  }
): Promise<PreflightReportItem> {
  return requestJson<PreflightReportItem>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/revisions/${revisionId}/preflight`,
    {
      method: "POST",
      body: payload ? JSON.stringify(payload) : JSON.stringify({}),
    }
  );
}

export async function createRevisionExport(
  organizationId: string,
  jobId: string,
  payload: CreateExportPayload
): Promise<ExportRecordItem> {
  return requestJson<ExportRecordItem>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/exports`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function getExportDetail(
  organizationId: string,
  exportId: string
): Promise<ExportRecordItem> {
  return requestJson<ExportRecordItem>(
    `/api/v1/organizations/${organizationId}/exports/${exportId}`
  );
}

export async function retryExport(
  organizationId: string,
  exportId: string
): Promise<ExportRecordItem> {
  return requestJson<ExportRecordItem>(
    `/api/v1/organizations/${organizationId}/exports/${exportId}/retry`,
    { method: "POST" }
  );
}

export async function createExportDownloadLink(
  organizationId: string,
  exportId: string
): Promise<ExportDownloadLinkItem> {
  return requestJson<ExportDownloadLinkItem>(
    `/api/v1/organizations/${organizationId}/exports/${exportId}/download-link`,
    { method: "POST" }
  );
}

export async function getJobRevisions(
  organizationId: string,
  jobId: string
): Promise<JobRevisionsState> {
  return requestJson<JobRevisionsState>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/revisions`
  );
}

export async function getRevisionDetail(
  organizationId: string,
  jobId: string,
  revisionId: string
): Promise<RevisionDetailResponse> {
  return requestJson<RevisionDetailResponse>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/revisions/${revisionId}`
  );
}

export async function restoreJobRevision(
  organizationId: string,
  jobId: string,
  revisionId: string,
  payload: RevisionRestorePayload = {}
): Promise<RevisionRestoreResponse> {
  return requestJson<RevisionRestoreResponse>(
    `/api/v1/organizations/${organizationId}/jobs/${jobId}/revisions/${revisionId}/restore`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function resolveApiUrl(relativePath: string): string {
  if (/^https?:\/\//i.test(relativePath)) {
    return relativePath;
  }
  const { apiBaseUrl } = getPublicEnv();
  const normalized = relativePath.startsWith("/") ? relativePath : `/${relativePath}`;
  return `${apiBaseUrl}${normalized}`;
}
