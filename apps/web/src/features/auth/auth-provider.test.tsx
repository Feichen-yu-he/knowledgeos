import { StrictMode } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LoginPage from "@/app/login/page";
import { ApiError } from "@/lib/api/client";

import { AuthProvider, useAuth } from "./auth-provider";
import type { AuthSession } from "./types";

const testDoubles = vi.hoisted(() => ({
  getCurrentUser: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  replace: vi.fn(),
}));

vi.mock("./api", () => ({
  authApi: {
    getCurrentUser: testDoubles.getCurrentUser,
    login: testDoubles.login,
    logout: testDoubles.logout,
  },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: testDoubles.replace }),
}));

const validSession: AuthSession = {
  user: {
    id: "2f76ec47-4ff9-4896-ab91-2eefea23bdb7",
    email: "admin@example.com",
    display_name: "Knowledge Admin",
  },
  tenant: {
    id: "dfcd8e27-c68f-4026-980b-015b40db9285",
    name: "Example Tenant",
    slug: "example-tenant",
  },
  roles: ["admin"],
};

const newerSession: AuthSession = {
  ...validSession,
  user: {
    ...validSession.user,
    id: "9e3c7929-dba0-44e9-a630-6eb433a24388",
    email: "new-admin@example.com",
  },
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

function AuthStateProbe() {
  const { status, session, errorMessage, refreshSession } = useAuth();

  return (
    <div>
      <output data-testid="auth-status">{status}</output>
      <output data-testid="auth-email">{session?.user.email ?? ""}</output>
      <output data-testid="auth-error">{errorMessage ?? ""}</output>
      <button type="button" onClick={() => void refreshSession()}>
        重新检查
      </button>
    </div>
  );
}

type AuthControlProbeProps = {
  onConcurrentRefresh?: (first: Promise<unknown>, second: Promise<unknown>) => void;
  onRefresh?: (promise: Promise<unknown>) => void;
};

function AuthControlProbe({ onConcurrentRefresh, onRefresh }: AuthControlProbeProps) {
  const { status, session, login, logout, refreshSession } = useAuth();

  return (
    <div>
      <output data-testid="control-auth-status">{status}</output>
      <output data-testid="control-auth-email">{session?.user.email ?? ""}</output>
      <button
        type="button"
        onClick={() => {
          const first = refreshSession();
          const second = refreshSession();
          onConcurrentRefresh?.(first, second);
        }}
      >
        并发刷新
      </button>
      <button type="button" onClick={() => onRefresh?.(refreshSession())}>
        开始刷新
      </button>
      <button
        type="button"
        onClick={() => void login({ email: "new-admin@example.com", password: "secret" })}
      >
        执行登录
      </button>
      <button type="button" onClick={() => void logout()}>
        执行退出
      </button>
    </div>
  );
}

describe("AuthProvider initial session state machine", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("maps a 401 from /auth/me to unauthenticated", async () => {
    testDoubles.getCurrentUser.mockRejectedValue(new ApiError("Authentication required", 401));

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("auth-status").textContent).toBe("unauthenticated"));
    expect(screen.getByTestId("auth-error").textContent).toBe("");
  });

  it("maps a structurally valid cross-realm API 401 to unauthenticated", async () => {
    testDoubles.getCurrentUser.mockRejectedValue({
      name: "ApiError",
      message: "Authentication required",
      status: 401,
    });

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("auth-status").textContent).toBe("unauthenticated"));
  });

  it("shows the login form after /auth/me returns 401", async () => {
    testDoubles.getCurrentUser.mockRejectedValue(new ApiError("Authentication required", 401));

    render(
      <AuthProvider>
        <LoginPage />
      </AuthProvider>,
    );

    expect(await screen.findByLabelText("企业邮箱")).toBeDefined();
    expect(screen.getByLabelText("密码")).toBeDefined();
    expect(screen.getByRole("button", { name: "登录工作台" })).toBeDefined();
    expect(screen.queryByText("正在确认登录状态…")).toBeNull();
  });

  it("leaves checking on a network error and can recover", async () => {
    testDoubles.getCurrentUser
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(validSession);

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("auth-status").textContent).toBe("error"));
    expect(screen.getByTestId("auth-error").textContent).not.toBe("");

    fireEvent.click(screen.getByRole("button", { name: "重新检查" }));

    await waitFor(() => expect(screen.getByTestId("auth-status").textContent).toBe("authenticated"));
  });

  it("leaves checking when the session response cannot be parsed", async () => {
    testDoubles.getCurrentUser.mockRejectedValue(
      new Error("Authentication response does not match the agreed contract"),
    );

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("auth-status").textContent).toBe("error"));
    expect(screen.getByTestId("auth-error").textContent).not.toBe("");
  });

  it("maps a valid /auth/me response to authenticated", async () => {
    testDoubles.getCurrentUser.mockResolvedValue(validSession);

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("auth-status").textContent).toBe("authenticated"));
    expect(screen.getByTestId("auth-email").textContent).toBe("admin@example.com");
  });

  it("does not remain checking when Strict Mode repeats the effect", async () => {
    testDoubles.getCurrentUser.mockRejectedValue(new ApiError("Authentication required", 401));

    render(
      <StrictMode>
        <AuthProvider>
          <AuthStateProbe />
        </AuthProvider>
      </StrictMode>,
    );

    await waitFor(() => expect(screen.getByTestId("auth-status").textContent).toBe("unauthenticated"));
    expect(testDoubles.getCurrentUser.mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});

describe("AuthProvider refresh coordination", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("returns one shared in-flight request to concurrent refresh callers", async () => {
    const refreshRequest = deferred<AuthSession>();
    const capturedPromises: Promise<unknown>[] = [];
    testDoubles.getCurrentUser
      .mockResolvedValueOnce(validSession)
      .mockReturnValue(refreshRequest.promise);

    render(
      <AuthProvider>
        <AuthControlProbe
          onConcurrentRefresh={(first, second) => capturedPromises.push(first, second)}
        />
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId("control-auth-status").textContent).toBe("authenticated");
    });

    fireEvent.click(screen.getByRole("button", { name: "并发刷新" }));

    await waitFor(() => expect(testDoubles.getCurrentUser).toHaveBeenCalledTimes(2));
    expect(capturedPromises).toHaveLength(2);
    expect(capturedPromises[0]).toBe(capturedPromises[1]);

    let results: unknown[] = [];
    await act(async () => {
      refreshRequest.resolve(validSession);
      results = await Promise.all(capturedPromises);
    });

    expect(results).toMatchObject([
      { status: "authenticated", session: validSession },
      { status: "authenticated", session: validSession },
    ]);
  });

  it("does not let an older refresh overwrite a later logout", async () => {
    const refreshRequest = deferred<AuthSession>();
    let refreshPromise: Promise<unknown> | undefined;
    testDoubles.getCurrentUser
      .mockResolvedValueOnce(validSession)
      .mockReturnValueOnce(refreshRequest.promise);
    testDoubles.logout.mockResolvedValue(undefined);

    render(
      <AuthProvider>
        <AuthControlProbe onRefresh={(promise) => (refreshPromise = promise)} />
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId("control-auth-status").textContent).toBe("authenticated");
    });

    fireEvent.click(screen.getByRole("button", { name: "开始刷新" }));
    await waitFor(() => expect(testDoubles.getCurrentUser).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole("button", { name: "执行退出" }));
    await waitFor(() => {
      expect(screen.getByTestId("control-auth-status").textContent).toBe("unauthenticated");
    });

    await act(async () => {
      refreshRequest.resolve(validSession);
      await refreshPromise!;
    });

    expect(screen.getByTestId("control-auth-status").textContent).toBe("unauthenticated");
    expect(screen.getByTestId("control-auth-email").textContent).toBe("");
  });

  it("does not let an older refresh overwrite a later login", async () => {
    const refreshRequest = deferred<AuthSession>();
    let refreshPromise: Promise<unknown> | undefined;
    testDoubles.getCurrentUser
      .mockRejectedValueOnce(new ApiError("Authentication required", 401))
      .mockReturnValueOnce(refreshRequest.promise);
    testDoubles.login.mockResolvedValue(newerSession);

    render(
      <AuthProvider>
        <AuthControlProbe onRefresh={(promise) => (refreshPromise = promise)} />
      </AuthProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId("control-auth-status").textContent).toBe("unauthenticated");
    });

    fireEvent.click(screen.getByRole("button", { name: "开始刷新" }));
    await waitFor(() => expect(testDoubles.getCurrentUser).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole("button", { name: "执行登录" }));
    await waitFor(() => {
      expect(screen.getByTestId("control-auth-email").textContent).toBe(
        "new-admin@example.com",
      );
    });

    await act(async () => {
      refreshRequest.resolve(validSession);
      await refreshPromise!;
    });

    expect(screen.getByTestId("control-auth-status").textContent).toBe("authenticated");
    expect(screen.getByTestId("control-auth-email").textContent).toBe(
      "new-admin@example.com",
    );
  });
});
