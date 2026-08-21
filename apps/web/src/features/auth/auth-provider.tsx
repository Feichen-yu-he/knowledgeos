"use client";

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
  login: (credentials: LoginRequest) => Promise<AuthSession>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<AuthState>;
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
  const stateRef = useRef<AuthState>(initialState);
  const authMutationVersionRef = useRef(0);
  const refreshInFlightRef = useRef<Promise<AuthState> | null>(null);

  const applyState = useCallback((nextState: AuthState) => {
    stateRef.current = nextState;
    setState(nextState);
  }, []);

  const refreshSession = useCallback((): Promise<AuthState> => {
    if (refreshInFlightRef.current) {
      return refreshInFlightRef.current;
    }

    const startingMutationVersion = authMutationVersionRef.current;
    let refreshPromise: Promise<AuthState>;
    refreshPromise = resolveCurrentUserState()
      .then((nextState) => {
        if (authMutationVersionRef.current === startingMutationVersion) {
          applyState(nextState);
          return nextState;
        }

        return stateRef.current;
      })
      .finally(() => {
        if (refreshInFlightRef.current === refreshPromise) {
          refreshInFlightRef.current = null;
        }
      });
    refreshInFlightRef.current = refreshPromise;
    return refreshPromise;
  }, [applyState]);

  useEffect(() => {
    let active = true;
    const startingMutationVersion = authMutationVersionRef.current;

    void resolveCurrentUserState().then((nextState) => {
      if (active && authMutationVersionRef.current === startingMutationVersion) {
        applyState(nextState);
      }
    });

    return () => {
      active = false;
    };
  }, [applyState]);

  const login = useCallback(async (credentials: LoginRequest) => {
    const session = await authApi.login(credentials);
    authMutationVersionRef.current += 1;
    applyState({ status: "authenticated", session, errorMessage: null });
    return session;
  }, [applyState]);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } catch (error) {
      if (!(isApiError(error) && error.status === 401)) {
        throw error;
      }
    }

    authMutationVersionRef.current += 1;
    applyState({ status: "unauthenticated", session: null, errorMessage: null });
  }, [applyState]);

  const value = useMemo<AuthContextValue>(
    () => ({ ...state, login, logout, refreshSession }),
    [login, logout, refreshSession, state],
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
