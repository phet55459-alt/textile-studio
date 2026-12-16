"use client";

import { usePathname } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  ApiClientError,
  clearRecordedSessionExpiry,
  createOrganization,
  getMe,
  getRecordedSessionExpiryMs,
  hasCsrfCookie,
  logout,
  recordSessionExpiresAt,
  refreshAuthSession,
  registerSessionExpiredHandler,
  selectOrganization,
} from "@/services/api-client";
import type { CurrentUserResponse, MembershipSummary, PermissionCode } from "@/types/api";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated" | "error";

export interface AuthContextValue {
  status: AuthStatus;
  me: CurrentUserResponse | null;
  activeOrganization: MembershipSummary | null;
  sessionExpired: boolean;
  errorMessage: string | null;
  workspaceRevision: number;
  hasPermission: (permission: PermissionCode) => boolean;
  setAuthenticatedUser: (nextMe: CurrentUserResponse, sessionExpiresAt?: string | null) => void;
  refreshSession: () => Promise<void>;
  switchOrganization: (organizationId: string) => Promise<void>;
  createWorkspace: (name: string) => Promise<void>;
  signOut: () => Promise<void>;
  clearExpiredNotice: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);
const PUBLIC_AUTH_ROUTES = new Set(["/login", "/register", "/accept-invitation"]);

export function AuthProvider({ children }: Readonly<{ children: ReactNode }>) {
  const pathname = usePathname();
  const pathnameRef = useRef(pathname);
  pathnameRef.current = pathname;
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [me, setMe] = useState<CurrentUserResponse | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [workspaceRevision, setWorkspaceRevision] = useState(0);
  const [sessionExpiresAtMs, setSessionExpiresAtMs] = useState<number | null>(null);

  const clearAuthState = useCallback((expired = false) => {
    clearRecordedSessionExpiry();
    setSessionExpiresAtMs(null);
    setMe(null);
    setStatus("unauthenticated");
    setSessionExpired(expired);
    setErrorMessage(null);
    setWorkspaceRevision((prev) => prev + 1);
  }, []);

  const refreshSession = useCallback(async () => {
    setStatus("loading");
    setErrorMessage(null);
    const recordedExpiry = getRecordedSessionExpiryMs();
    const onPublicAuthRoute =
      pathnameRef.current !== null && PUBLIC_AUTH_ROUTES.has(pathnameRef.current);
    if (onPublicAuthRoute && !hasCsrfCookie() && recordedExpiry === null) {
      clearAuthState(false);
      return;
    }
    if (hasCsrfCookie() && recordedExpiry !== null && recordedExpiry <= Date.now() + 60_000) {
      const refreshed = await refreshAuthSession();
      if (refreshed?.me) {
        setMe(refreshed.me);
        setStatus("authenticated");
        setSessionExpired(false);
        setSessionExpiresAtMs(recordSessionExpiresAt(refreshed.session_expires_at));
        return;
      }
      if (refreshed === null && getRecordedSessionExpiryMs() === null) {
        clearAuthState(true);
        return;
      }
    }
    try {
      const current = await getMe();
      setMe(current);
      setStatus("authenticated");
      setSessionExpired(false);
      const nextExp = getRecordedSessionExpiryMs();
      if (nextExp !== null) {
        setSessionExpiresAtMs(nextExp);
      }
    } catch (error) {
      if (error instanceof ApiClientError && error.statusCode === 401) {
        clearAuthState(error.code === "SESSION_EXPIRED" || error.code === "SESSION_REVOKED");
        return;
      }
      setMe(null);
      setStatus("error");
      setErrorMessage(
        error instanceof ApiClientError ? error.message : "Unable to verify session status."
      );
    }
  }, [clearAuthState]);

  useEffect(() => {
    registerSessionExpiredHandler(() => {
      clearAuthState(true);
    });
    void refreshSession();
    return () => {
      registerSessionExpiredHandler(null);
    };
  }, [clearAuthState, refreshSession]);

  // Proactively rotate short-lived access cookies before expiration while the workspace is open.
  useEffect(() => {
    if (status !== "authenticated" || sessionExpiresAtMs === null || !hasCsrfCookie()) {
      return;
    }
    const msUntilRefresh = Math.max(30_000, sessionExpiresAtMs - Date.now() - 90_000);
    const timer = window.setTimeout(() => {
      void (async () => {
        const refreshed = await refreshAuthSession();
        if (refreshed?.me) {
          setMe(refreshed.me);
          setSessionExpiresAtMs(recordSessionExpiresAt(refreshed.session_expires_at));
        }
      })();
    }, Math.min(msUntilRefresh, 2_147_483_647));
    return () => {
      window.clearTimeout(timer);
    };
  }, [sessionExpiresAtMs, status]);

  const setAuthenticatedUser = useCallback(
    (nextMe: CurrentUserResponse, sessionExpiresAt?: string | null) => {
      if (sessionExpiresAt) {
        setSessionExpiresAtMs(recordSessionExpiresAt(sessionExpiresAt));
      } else {
        const fallbackExp = getRecordedSessionExpiryMs();
        if (fallbackExp !== null) {
          setSessionExpiresAtMs(fallbackExp);
        }
      }
      setMe(nextMe);
      setStatus("authenticated");
      setSessionExpired(false);
      setErrorMessage(null);
      setWorkspaceRevision((prev) => prev + 1);
    },
    []
  );

  const switchOrganization = useCallback(async (organizationId: string) => {
    const updated = await selectOrganization(organizationId);
    setMe(updated);
    setWorkspaceRevision((prev) => prev + 1);
  }, []);

  const createWorkspace = useCallback(async (name: string) => {
    const updated = await createOrganization({ name });
    setMe(updated);
    setWorkspaceRevision((prev) => prev + 1);
  }, []);

  const signOut = useCallback(async () => {
    try {
      await logout();
    } catch (error) {
      // If the server session or CSRF cookie already expired, clear local auth state cleanly
      // instead of raising an uncaught ApiClientError during sign-out navigation.
      if (
        error instanceof ApiClientError &&
        (error.statusCode === 401 || error.statusCode === 403)
      ) {
        return;
      }
      throw error;
    } finally {
      clearAuthState(false);
    }
  }, [clearAuthState]);

  const clearExpiredNotice = useCallback(() => {
    setSessionExpired(false);
  }, []);

  const activeOrganization = me?.active_organization ?? null;

  const hasPermission = useCallback(
    (permission: PermissionCode): boolean => {
      if (!activeOrganization) {
        return false;
      }
      return activeOrganization.permissions.includes(permission);
    },
    [activeOrganization]
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      me,
      activeOrganization,
      sessionExpired,
      errorMessage,
      workspaceRevision,
      hasPermission,
      setAuthenticatedUser,
      refreshSession,
      switchOrganization,
      createWorkspace,
      signOut,
      clearExpiredNotice,
    }),
    [
      status,
      me,
      activeOrganization,
      sessionExpired,
      errorMessage,
      workspaceRevision,
      hasPermission,
      setAuthenticatedUser,
      refreshSession,
      switchOrganization,
      createWorkspace,
      signOut,
      clearExpiredNotice,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider.");
  }
  return ctx;
}
