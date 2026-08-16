import { StrictMode } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
