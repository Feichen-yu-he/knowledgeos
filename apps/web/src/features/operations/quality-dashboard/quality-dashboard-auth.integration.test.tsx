import { useEffect, useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthGate, AuthProvider, useAuth, type AuthSession } from "@/features/auth";
import { ApiError } from "@/lib/api/client";

import { QualityDashboardWorkspace } from "./quality-dashboard-workspace";
import { fastApiQualityDashboardResponse } from "./test-fixtures";

const testDoubles = vi.hoisted(() => ({
  getCurrentUser: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  dashboardFetch: vi.fn(),
  routerReplace: vi.fn(),
}));

vi.mock("@/features/auth/api", () => ({
  authApi: {
    getCurrentUser: testDoubles.getCurrentUser,
    login: testDoubles.login,
    logout: testDoubles.logout,
  },
}));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return {
    ...actual,
    qualityDashboardApi: { fetch: testDoubles.dashboardFetch },
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: testDoubles.routerReplace }),
}));

const adminSession: AuthSession = {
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

function AuthStatusProbe() {
  const { status } = useAuth();
  return <output data-testid="auth-status">{status}</output>;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

function ProtectedStateProbe({ onMount }: { onMount: () => void }) {
  const { refreshSession } = useAuth();
  const [count, setCount] = useState(0);

  useEffect(() => {
    onMount();
  }, [onMount]);

  return (
    <div>
      <output data-testid="protected-count">{count}</output>
      <button type="button" onClick={() => setCount((value) => value + 1)}>
        增加局部状态
      </button>
      <button type="button" onClick={() => void refreshSession()}>
        刷新会话
      </button>
    </div>
  );
}

function renderAuthenticatedDashboard() {
  return render(
    <AuthProvider>
      <AuthStatusProbe />
      <AuthGate>
        <QualityDashboardWorkspace />
      </AuthGate>
    </AuthProvider>,
  );
}

describe("quality dashboard 401 integration with AuthProvider and AuthGate", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("redirects an expired admin session without remounting the dashboard in a loop", async () => {
    testDoubles.getCurrentUser
      .mockResolvedValueOnce(adminSession)
      .mockRejectedValueOnce(new ApiError("Authentication required", 401));
    testDoubles.dashboardFetch.mockRejectedValue(
      new ApiError("Authentication required", 401),
    );

    renderAuthenticatedDashboard();

    await waitFor(() => {
      expect(screen.getByTestId("auth-status").textContent).toBe("unauthenticated");
    });
    await waitFor(() => {
      expect(testDoubles.routerReplace).toHaveBeenCalledWith("/login");
    });

    expect(screen.getByText("正在前往登录页面…")).toBeTruthy();
    expect(testDoubles.getCurrentUser).toHaveBeenCalledTimes(2);
    expect(testDoubles.dashboardFetch).toHaveBeenCalledOnce();
    expect(screen.queryByText("看板加载失败")).toBeNull();
  });

  it("retries the dashboard locally and reaches ready when the refreshed session stays authenticated", async () => {
    testDoubles.getCurrentUser
      .mockResolvedValueOnce(adminSession)
      .mockResolvedValueOnce(adminSession);
    testDoubles.dashboardFetch
      .mockRejectedValueOnce(new ApiError("Authentication required", 401))
      .mockResolvedValueOnce(fastApiQualityDashboardResponse);

    renderAuthenticatedDashboard();

    await waitFor(() => {
      expect(testDoubles.getCurrentUser).toHaveBeenCalledTimes(2);
      expect(testDoubles.dashboardFetch).toHaveBeenCalledTimes(2);
    });
    expect(await screen.findByLabelText("文档数：5")).toBeTruthy();
    expect(screen.getByLabelText("已评分文档数：3")).toBeTruthy();
    expect(screen.getByTestId("auth-status").textContent).toBe("authenticated");
    expect(screen.queryByRole("status", { name: "看板加载中" })).toBeNull();
    expect(testDoubles.routerReplace).not.toHaveBeenCalled();
  });

  it("stops after one refresh and one retry when the dashboard keeps returning 401", async () => {
    testDoubles.getCurrentUser.mockResolvedValue(adminSession);
    testDoubles.dashboardFetch.mockRejectedValue(
      new ApiError("Authentication required", 401),
    );

    renderAuthenticatedDashboard();

    expect(
      await screen.findByText("登录状态已刷新，但质量看板仍然未授权。请重新登录后重试。"),
    ).toBeTruthy();
    expect(screen.getByText("看板加载失败")).toBeTruthy();
    expect(screen.queryByRole("status", { name: "看板加载中" })).toBeNull();
    expect(testDoubles.getCurrentUser).toHaveBeenCalledTimes(2);
    expect(testDoubles.dashboardFetch).toHaveBeenCalledTimes(2);
  });

  it("shares one session refresh when two dashboards receive 401 concurrently", async () => {
    testDoubles.getCurrentUser.mockResolvedValue(adminSession);
    testDoubles.dashboardFetch
      .mockRejectedValueOnce(new ApiError("Authentication required", 401))
      .mockRejectedValueOnce(new ApiError("Authentication required", 401))
      .mockResolvedValue(fastApiQualityDashboardResponse);

    render(
      <AuthProvider>
        <AuthStatusProbe />
        <AuthGate>
          <QualityDashboardWorkspace />
          <QualityDashboardWorkspace />
        </AuthGate>
      </AuthProvider>,
    );

    expect(await screen.findAllByLabelText("文档数：5")).toHaveLength(2);
    expect(testDoubles.getCurrentUser).toHaveBeenCalledTimes(2);
    expect(testDoubles.dashboardFetch).toHaveBeenCalledTimes(4);
  });

  it("preserves a non-dashboard subtree and its local state during session refresh", async () => {
    const refreshRequest = deferred<AuthSession>();
    const onMount = vi.fn();
    testDoubles.getCurrentUser
      .mockResolvedValueOnce(adminSession)
      .mockReturnValueOnce(refreshRequest.promise);

    render(
      <AuthProvider>
        <AuthStatusProbe />
        <AuthGate>
          <ProtectedStateProbe onMount={onMount} />
        </AuthGate>
      </AuthProvider>,
    );

    expect((await screen.findByTestId("protected-count")).textContent).toBe("0");
    fireEvent.click(screen.getByRole("button", { name: "增加局部状态" }));
    expect(screen.getByTestId("protected-count").textContent).toBe("1");

    fireEvent.click(screen.getByRole("button", { name: "刷新会话" }));
    await waitFor(() => expect(testDoubles.getCurrentUser).toHaveBeenCalledTimes(2));
    expect(screen.getByTestId("protected-count").textContent).toBe("1");
    expect(onMount).toHaveBeenCalledOnce();

    await act(async () => {
      refreshRequest.resolve(adminSession);
      await refreshRequest.promise;
    });

    await waitFor(() => {
      expect(screen.getByTestId("auth-status").textContent).toBe("authenticated");
    });
    expect(screen.getByTestId("protected-count").textContent).toBe("1");
    expect(onMount).toHaveBeenCalledOnce();
  });
});
