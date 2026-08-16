import { afterEach, describe, expect, it, vi } from "vitest";

import { authApi, parseAuthSession } from "./api";

const validAuthSession = {
  user: {
    id: "c6f2d4ce-f5d6-4661-98ee-3a5c582069f3",
    email: "member@example.com",
    display_name: "Knowledge Member",
  },
  tenant: {
    id: "e73bdc4e-2a73-4a31-8bd1-c8b1d57754b0",
    name: "Knowledge Team",
    slug: "knowledge-team",
  },
  roles: ["tenant_admin", "knowledge_editor"],
};

describe("parseAuthSession", () => {
  it("parses the backend user, tenant, and roles response", () => {
    expect(parseAuthSession(validAuthSession)).toEqual(validAuthSession);
  });

  it.each(["user", "tenant", "roles"] as const)("rejects a response missing %s", (field) => {
    const invalidResponse: Record<string, unknown> = { ...validAuthSession };
    delete invalidResponse[field];

    expect(() => parseAuthSession(invalidResponse)).toThrow(
      "Authentication response does not match the agreed contract",
    );
  });
});

describe("authApi.getCurrentUser", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("uses the same-origin endpoint with a finite abort deadline", async () => {
    const timeoutSignal = AbortSignal.abort(new DOMException("Request timed out", "TimeoutError"));
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout").mockReturnValue(timeoutSignal);
    const fetchMock = vi.fn((_url: string | URL | Request, init?: RequestInit) => {
      expect(init?.signal).toBe(timeoutSignal);
      throw timeoutSignal.reason;
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(authApi.getCurrentUser()).rejects.toMatchObject({ name: "TimeoutError" });
    expect(timeoutSpy).toHaveBeenCalledWith(10_000);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/auth/me",
      expect.objectContaining({ credentials: "include", method: "GET" }),
    );
  });
});
