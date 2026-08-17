import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";

import { QualityDashboardWorkspace } from "./quality-dashboard-workspace";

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

const sampleDashboard = {
  generated_at: "2026-08-17T10:00:00Z",
  scale: { document_count: 128, chunk_count: 1460, tenant_count: 3 },
  quality: {
    average_score: 0.74,
    distribution: [
      { min: 0, max: 0.2, document_count: 5 },
      { min: 0.2, max: 0.4, document_count: 12 },
      { min: 0.4, max: 0.6, document_count: 18 },
      { min: 0.6, max: 0.8, document_count: 41 },
      { min: 0.8, max: 1.0, document_count: 52 },
    ],
  },
  processing: { parse_failed_document_count: 7, deduplication_hit_count: 23 },
};

const emptyDashboard = {
  generated_at: "2026-08-17T10:00:00Z",
  scale: { document_count: 0, chunk_count: 0, tenant_count: 1 },
  quality: { average_score: null, distribution: [] },
  processing: { parse_failed_document_count: 0, deduplication_hit_count: 0 },
};

beforeEach(() => {
  vi.clearAllMocks();
  useAuthMock.mockReturnValue({ session: adminSession, refreshSession: refreshSessionMock });
  dashboardFetchMock.mockResolvedValue(sampleDashboard);
});

afterEach(() => {
  cleanup();
});

describe("QualityDashboardWorkspace permissions", () => {
  it("renders an access-denied panel for non-admin users without fetching data", async () => {
    useAuthMock.mockReturnValue({ session: viewerSession, refreshSession: refreshSessionMock });

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("暂无查看权限")).toBeTruthy();
    expect(screen.queryByText("文档数")).toBeNull();
    expect(dashboardFetchMock).not.toHaveBeenCalled();
  });
});

describe("QualityDashboardWorkspace rendering", () => {
  it("renders scale cards, distribution and processing metrics for admins", async () => {
    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("文档数")).toBeTruthy();
    expect(screen.getByText("128")).toBeTruthy();
    expect(screen.getByText("1,460")).toBeTruthy();
    expect(screen.getByText("平均质量分")).toBeTruthy();
    expect(screen.getByText("0.74")).toBeTruthy();
    expect(screen.getByText("质量分分布")).toBeTruthy();
    expect(screen.getByText("0.8–1.0")).toBeTruthy();
    expect(screen.getByText("解析失败文档数")).toBeTruthy();
    expect(screen.getByText("7")).toBeTruthy();
    expect(screen.getByText("去重命中数")).toBeTruthy();
    expect(dashboardFetchMock).toHaveBeenCalledOnce();
  });

  it("renders the empty state when the pipeline has no data", async () => {
    dashboardFetchMock.mockResolvedValue(emptyDashboard);

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("暂无质量数据")).toBeTruthy();
  });

  it("renders an error panel with a reload action when loading fails", async () => {
    dashboardFetchMock.mockRejectedValueOnce(new ApiError("看板不可用", 500)).mockResolvedValue(sampleDashboard);

    render(<QualityDashboardWorkspace />);

    expect(await screen.findByText("看板加载失败")).toBeTruthy();
    expect(screen.getByText("看板数据暂时不可用，请稍后重新加载。")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "重新加载" }));

    expect(await screen.findByText("文档数")).toBeTruthy();
  });

  it("shows a loading skeleton before data arrives", () => {
    render(<QualityDashboardWorkspace />);

    expect(screen.getByRole("status", { name: "看板加载中" })).toBeTruthy();
  });
});
