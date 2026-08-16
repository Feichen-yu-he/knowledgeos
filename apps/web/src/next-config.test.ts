import { describe, expect, it } from "vitest";

import nextConfig from "../next.config";

describe("next.config proxy timeout", () => {
  it("raises the rewrite proxy timeout to cover the silent rerank + LLM phase", () => {
    expect(nextConfig.experimental?.proxyTimeout).toBe(300000);
  });
});
