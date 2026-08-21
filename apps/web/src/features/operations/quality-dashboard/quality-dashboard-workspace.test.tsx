import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";

import { QualityDashboardWorkspace } from "./quality-dashboard-workspace";
import {
  emptyQualityDashboardResponse,
  fastApiQualityDashboardResponse,
  unscoredQualityDashboardResponse,
} from "./test-fixtures";

const { dashboardFetchMock, useAuthMock, refreshSessionMock } = vi.hoisted(() => ({
  dashboardFetchMock: vi.fn(),
  useAuthMock: vi.fn(),
  refreshSessionMock: vi.fn(),
}));

vi.mock("@/features/auth", () => ({
  useAuth: () => useAuthMock(),
}));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, qualityDashboardApi: { fetch: dashboardFetchMock } };
});

const adminSession = {
  user: { id: "u1", email: "a@b.c", display_name: "Admin" },
  tenant: { id: "t1", name: "T", slug: "t" },
  roles: ["admin"],
};

const viewerSession = {
  user: { id: "u2", email: "v@b.c", display_name: "Viewer" },
  tenant: { id: "t1", name: "T", slug: "t" },
  roles: ["viewer"],
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

beforeEach(() => {
  vi.clearAllMocks();
  refreshSessionMock.mockResolvedValue({
    status: "unauthenticated",
    session: null,
    errorMessage: null,
  });
  useAuthMock.mockReturnValue({ session: adminSession, refreshSession: refreshSessionMock });
  dashboardFetchMock.mockResolvedValue(fastApiQualityDashboardResponse);
});

afterEach(() => {
  cleanup();
});

describe("QualityDashboardWorkspace permissions", () => {
  it("renders an access-denied panel for a known non-admin without fetching", async () => {
    useAuthMock.mockReturnValue({ session: viewerSession, refreshSession: refreshSessionMock });

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("暂无查看权限")).toBeTruthy();
    expect(dashboardFetchMock).not.toHaveBeenCalled();
  });

  it("refreshes the session after a 401 response", async () => {
    dashboardFetchMock.mockRejectedValue(new ApiError("Authentication required", 401));

    render(<QualityDashboardWorkspace />);

    await waitFor(() => expect(refreshSessionMock).toHaveBeenCalledOnce());
    expect(screen.queryByText("看板加载失败")).toBeNull();
  });

  it("renders access denied after a backend 403 response", async () => {
    dashboardFetchMock.mockRejectedValue(new ApiError("Insufficient role", 403));

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("暂无查看权限")).toBeTruthy();
    expect(refreshSessionMock).not.toHaveBeenCalled();
  });
});

describe("QualityDashboardWorkspace rendering", () => {
  it("shows a loading skeleton while the request is pending", () => {
    dashboardFetchMock.mockReturnValue(new Promise(() => undefined));

    render(<QualityDashboardWorkspace />);

    expect(screen.getByRole("status", { name: "看板加载中" })).toBeTruthy();
  });

  it("renders every frozen dashboard metric", async () => {
    render(<QualityDashboardWorkspace />);

    expect(await screen.findByLabelText("文档数：5")).toBeTruthy();
    expect(screen.getByLabelText("Chunk 数：4")).toBeTruthy();
    expect(screen.getByText("来源类型")).toBeTruthy();
    expect(screen.getByLabelText("connector：1")).toBeTruthy();
    expect(screen.getByLabelText("upload：4")).toBeTruthy();
    expect(screen.getByLabelText("已评分文档数：3")).toBeTruthy();
    expect(screen.getByLabelText("平均质量分：0.63")).toBeTruthy();
    expect(screen.getByLabelText("低质量文档数：1")).toBeTruthy();
    expect(screen.getByText("0.75-1.00")).toBeTruthy();
    expect(screen.getByLabelText("失败文档数：2")).toBeTruthy();
    expect(screen.getByLabelText("重复文档数：1")).toBeTruthy();
    expect(screen.queryByText(/数据更新于/)).toBeNull();
    expect(dashboardFetchMock).toHaveBeenCalledOnce();
    expect(dashboardFetchMock.mock.calls[0]?.[0]).toBeInstanceOf(AbortSignal);
  });

  it("renders the empty state only when every dashboard fact is zero", async () => {
    dashboardFetchMock.mockResolvedValue(emptyQualityDashboardResponse);

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("暂无质量数据")).toBeTruthy();
  });

  it("keeps document metrics visible when documents have no scores", async () => {
    dashboardFetchMock.mockResolvedValue(unscoredQualityDashboardResponse);

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByLabelText("文档数：2")).toBeTruthy();
    expect(screen.getByLabelText("平均质量分：暂无评分")).toBeTruthy();
    expect(screen.queryByText("暂无质量数据")).toBeNull();
  });
});

describe("QualityDashboardWorkspace failures and retries", () => {
  it("renders a service error for a 500 response", async () => {
    dashboardFetchMock.mockRejectedValue(new ApiError("Internal Server Error", 500));

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("看板加载失败")).toBeTruthy();
    expect(screen.getByText("看板数据暂时不可用，请稍后重新加载。")).toBeTruthy();
  });

  it("renders a network-specific error when fetch cannot connect", async () => {
    dashboardFetchMock.mockRejectedValue(new TypeError("Failed to fetch"));

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("无法连接运营服务，请检查网络后重新加载。")).toBeTruthy();
  });

  it("retries with a fresh signal and renders the recovered response", async () => {
    dashboardFetchMock
      .mockRejectedValueOnce(new ApiError("Internal Server Error", 500))
      .mockResolvedValueOnce(fastApiQualityDashboardResponse);

    render(<QualityDashboardWorkspace />);
    expect(await screen.findByText("看板加载失败")).toBeTruthy();
    const firstSignal = dashboardFetchMock.mock.calls[0]?.[0] as AbortSignal;

    fireEvent.click(screen.getByRole("button", { name: "重新加载" }));

    expect(await screen.findByLabelText("文档数：5")).toBeTruthy();
    const secondSignal = dashboardFetchMock.mock.calls[1]?.[0] as AbortSignal;
    expect(dashboardFetchMock).toHaveBeenCalledTimes(2);
    expect(firstSignal.aborted).toBe(true);
    expect(secondSignal).not.toBe(firstSignal);
  });
});

describe("QualityDashboardWorkspace request lifecycle", () => {
  it("aborts the in-flight request when the component unmounts", () => {
    dashboardFetchMock.mockReturnValue(new Promise(() => undefined));
    const { unmount } = render(<QualityDashboardWorkspace />);
    const signal = dashboardFetchMock.mock.calls[0]?.[0] as AbortSignal;

    expect(signal.aborted).toBe(false);
    unmount();

    expect(signal.aborted).toBe(true);
  });

  it("ignores a late response from an obsolete request", async () => {
    const firstRequest = deferred<typeof fastApiQualityDashboardResponse>();
    const secondRequest = deferred<typeof emptyQualityDashboardResponse>();
    let authValue = { session: adminSession, refreshSession: refreshSessionMock };
    useAuthMock.mockImplementation(() => authValue);
    dashboardFetchMock
      .mockReturnValueOnce(firstRequest.promise)
      .mockReturnValueOnce(secondRequest.promise);
    const { rerender } = render(<QualityDashboardWorkspace />);
    const firstSignal = dashboardFetchMock.mock.calls[0]?.[0] as AbortSignal;

    authValue = {
      session: {
        ...adminSession,
        tenant: { ...adminSession.tenant, id: "t2", slug: "t2" },
      },
      refreshSession: refreshSessionMock,
    };
    rerender(<QualityDashboardWorkspace />);
    expect(firstSignal.aborted).toBe(true);

    await act(async () => {
      firstRequest.resolve(fastApiQualityDashboardResponse);
      await firstRequest.promise;
    });
    expect(screen.getByRole("status", { name: "看板加载中" })).toBeTruthy();

    await act(async () => {
      secondRequest.resolve(emptyQualityDashboardResponse);
      await secondRequest.promise;
    });
    expect(await screen.findByText("暂无质量数据")).toBeTruthy();
  });
});
