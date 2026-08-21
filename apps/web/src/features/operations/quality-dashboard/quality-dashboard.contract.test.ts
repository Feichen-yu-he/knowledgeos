import { afterEach, describe, expect, it, vi } from "vitest";

import { qualityDashboardApi } from "./api";
import { fastApiQualityDashboardResponse } from "./test-fixtures";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("quality dashboard FastAPI contract", () => {
  it("consumes the real backend response shape from the production endpoint", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(fastApiQualityDashboardResponse), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();

    await expect(qualityDashboardApi.fetch(controller.signal)).resolves.toEqual(
      fastApiQualityDashboardResponse,
    );
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/admin/quality-dashboard",
      expect.objectContaining({
        method: "GET",
        cache: "no-store",
        credentials: "include",
        signal: controller.signal,
      }),
    );
  });
});
