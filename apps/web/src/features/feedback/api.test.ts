import { afterEach, describe, expect, it, vi } from "vitest";

import { feedbackApi, parseFeedback } from "./api";

const validFeedback = {
  id: "9d0f2b1a-4c6e-4b8a-9d5f-2e1a0b3c4d5e",
  message_id: "a1b2c3d4-5e6f-4a7b-8c9d-0e1f2a3b4c5d",
  rating: "not_helpful",
  reason: "没有引用到相关章节",
  created_at: "2026-08-16T10:06:00Z",
  updated_at: "2026-08-16T10:06:00Z",
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("parseFeedback", () => {
  it("parses a valid feedback object", () => {
    expect(parseFeedback(validFeedback)).toEqual(validFeedback);
  });

  it("rejects an invalid rating", () => {
    expect(() => parseFeedback({ ...validFeedback, rating: "meh" })).toThrow(
      "Feedback response does not match the agreed contract",
    );
  });

  it("rejects a missing message id", () => {
    const { message_id: _id, ...broken } = validFeedback;
    expect(() => parseFeedback(broken)).toThrow("Feedback response does not match the agreed contract");
  });
});

describe("feedbackApi.submit", () => {
  it("posts to the message feedback endpoint and parses the response", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify(validFeedback), { status: 200, headers: { "Content-Type": "application/json" } }),
      );

    vi.stubGlobal("fetch", fetchMock);

    await expect(
      feedbackApi.submit(validFeedback.message_id, { rating: "not_helpful", reason: "没有引用到相关章节" }),
    ).resolves.toEqual(validFeedback);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toContain(`/api/v1/messages/${validFeedback.message_id}/feedback`);
    expect(init.method).toBe("POST");
  });
});
