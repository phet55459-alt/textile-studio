"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import {
  ApiClientError,
  createOrganization,
  getMe,
  logout,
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
  setAuthenticatedUser: (nextMe: CurrentUserResponse) => void;
  refreshSession: () => Promise<void>;
  switchOrganization: (organizationId: string) => Promise<void>;
  createWorkspace: (name: string) => Promise<void>;
  signOut: () => Promise<void>;
  clearExpiredNotice: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: Readonly<{ children: ReactNode }>) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [me, setMe] = useState<CurrentUserResponse | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [workspaceRevision, setWorkspaceRevision] = useState(0);

  const clearAuthState = useCallback((expired = false) => {
    setMe(null);
    setStatus("unauthenticated");
    setSessionExpired(expired);
    setErrorMessage(null);
    setWorkspaceRevision((prev) => prev + 1);
  }, []);

  const refreshSession = useCallback(async () => {
    setStatus("loading");
    setErrorMessage(null);
    try {
      const current = await getMe();
      setMe(current);
      setStatus("authenticated");
      setSessionExpired(false);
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

  const setAuthenticatedUser = useCallback((nextMe: CurrentUserResponse) => {
    setMe(nextMe);
    setStatus("authenticated");
    setSessionExpired(false);
    setErrorMessage(null);
    setWorkspaceRevision((prev) => prev + 1);
  }, []);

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
