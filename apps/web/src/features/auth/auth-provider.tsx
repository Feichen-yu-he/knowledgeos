"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { isApiError } from "@/lib/api/client";

import { authApi } from "./api";
import { getSessionErrorMessage } from "./error-messages";
import type { AuthSession, AuthStatus, LoginRequest } from "./types";

type AuthState = {
  status: AuthStatus;
  session: AuthSession | null;
  errorMessage: string | null;
};

type AuthContextValue = AuthState & {
  sessionRevision: number;
  login: (credentials: LoginRequest) => Promise<AuthSession>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

const initialState: AuthState = {
  status: "checking",
  session: null,
  errorMessage: null,
};

async function resolveCurrentUserState(): Promise<AuthState> {
  try {
    const session = await authApi.getCurrentUser();
    return { status: "authenticated", session, errorMessage: null };
  } catch (error) {
    if (isApiError(error) && error.status === 401) {
      return { status: "unauthenticated", session: null, errorMessage: null };
    }

    return { status: "error", session: null, errorMessage: getSessionErrorMessage(error) };
  }
}

export type AuthProviderProps = {
  children: ReactNode;
};

export function AuthProvider({ children }: AuthProviderProps) {
  const [state, setState] = useState<AuthState>(initialState);
  const [sessionRevision, setSessionRevision] = useState(0);

  const refreshSession = useCallback(async () => {
    setState(initialState);
    setState(await resolveCurrentUserState());
    setSessionRevision((revision) => revision + 1);
  }, []);

  useEffect(() => {
    let active = true;

    void resolveCurrentUserState().then((nextState) => {
      if (active) {
        setState(nextState);
      }
    });

    return () => {
      active = false;
    };
  }, []);

  const login = useCallback(async (credentials: LoginRequest) => {
    const session = await authApi.login(credentials);
    setState({ status: "authenticated", session, errorMessage: null });
    return session;
  }, []);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } catch (error) {
      if (!(isApiError(error) && error.status === 401)) {
        throw error;
      }
    }

    setState({ status: "unauthenticated", session: null, errorMessage: null });
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({ ...state, sessionRevision, login, logout, refreshSession }),
    [login, logout, refreshSession, sessionRevision, state],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);

  if (!context) {
    throw new Error("useAuth must be used within AuthProvider");
  }

  return context;
}
