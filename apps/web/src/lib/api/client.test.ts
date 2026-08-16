import { describe, expect, it } from "vitest";

import { ApiError, isApiError } from "./client";

describe("isApiError", () => {
  it("recognizes a local ApiError", () => {
    expect(isApiError(new ApiError("Authentication required", 401))).toBe(true);
  });

  it("recognizes a structurally valid ApiError from another realm", () => {
    expect(isApiError({ name: "ApiError", message: "Authentication required", status: 401 })).toBe(true);
  });

  it("does not treat unrelated failures as API errors", () => {
    expect(isApiError(new TypeError("Failed to fetch"))).toBe(false);
    expect(isApiError({ name: "ApiError", status: "401" })).toBe(false);
  });
});
