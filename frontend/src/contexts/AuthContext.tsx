import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api,
  ApiError,
  clearAuthState,
  setAuthCallbacks,
  setAuthToken,
  setCsrfToken,
  type LoginResponse,
  type UserInfo,
} from "../lib/api";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

export interface AuthContextValue {
  user: UserInfo | null;
  status: AuthStatus;
  sessionNotice: string | null;
  login: (username: string, password: string, rememberMe?: boolean) => Promise<LoginResponse>;
  refreshUser: () => Promise<UserInfo | null>;
  logout: () => void;
  clearSessionNotice: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const qc = useQueryClient();
  const [signedOut, setSignedOut] = useState(false);
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);
  const isAuthenticatedRef = useRef(false);

  const { data: me, isLoading, isError, error } = useQuery({
    queryKey: ["auth-me"],
    queryFn: ({ signal }) => api.getMe({ signal }),
    retry: false,
    enabled: !signedOut,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnMount: false,
  });

  useEffect(() => {
    isAuthenticatedRef.current = Boolean(me) && !signedOut;
    if (me?.csrf_token) {
      setCsrfToken(me.csrf_token);
    }
  }, [me, signedOut]);

  useEffect(() => {
    if (isError && error instanceof ApiError && (error.status === 401 || error.status === 403)) {
      clearAuthState();
      setSignedOut(true);
      qc.removeQueries({ queryKey: ["auth-me"] });
    }
  }, [isError, error, qc]);

  useEffect(() => {
    setAuthCallbacks({
      onSessionRefreshed: (session) => {
        setSessionNotice(null);
        setSignedOut(false);
        setAuthToken("");
        setCsrfToken(session.csrf_token);
        qc.setQueryData(["auth-me"], session.user);
      },
      onAuthExpired: (reason) => {
        if (!isAuthenticatedRef.current) {
          return;
        }
        isAuthenticatedRef.current = false;
        clearAuthState();
        setSignedOut(true);
        setSessionNotice(reason || "Your session has expired. Please sign in again.");
        qc.clear();
      },
    });
    return () => {
      setAuthCallbacks({});
    };
  }, [qc]);

  const login = useCallback(
    async (username: string, password: string, rememberMe?: boolean): Promise<LoginResponse> => {
      const res = rememberMe ? await api.login(username, password, true) : await api.login(username, password);
      isAuthenticatedRef.current = true;
      setSessionNotice(null);
      setSignedOut(false);
      setAuthToken("");
      setCsrfToken(res.csrf_token);
      qc.setQueryData(["auth-me"], res.user);
      return res;
    },
    [qc]
  );

  const refreshUser = useCallback(async (): Promise<UserInfo | null> => {
    try {
      const updated = await api.getMe();
      qc.setQueryData(["auth-me"], updated);
      return updated;
    } catch {
      return null;
    }
  }, [qc]);

  const logout = useCallback(() => {
    isAuthenticatedRef.current = false;
    void api.logout().catch(() => {});
    clearAuthState();
    setSignedOut(true);
    setSessionNotice(null);
    qc.clear();
  }, [qc]);

  const clearSessionNotice = useCallback(() => {
    setSessionNotice(null);
  }, []);

  const status: AuthStatus = useMemo(() => {
    if (signedOut) return "unauthenticated";
    if (me) return "authenticated";
    if (isError) return "unauthenticated";
    if (isLoading) return "loading";
    return "unauthenticated";
  }, [signedOut, me, isError, isLoading]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user: signedOut ? null : me ?? null,
      status,
      sessionNotice,
      login,
      refreshUser,
      logout,
      clearSessionNotice,
    }),
    [signedOut, me, status, sessionNotice, login, refreshUser, logout, clearSessionNotice]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export function useOptionalAuth(): AuthContextValue | null {
  return useContext(AuthContext);
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
