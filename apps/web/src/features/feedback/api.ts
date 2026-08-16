import { request } from "@/lib/api/client";

import type { FeedbackApi, FeedbackRatingApi, SubmitFeedbackRequestApi } from "./api-types";

const invalidFeedbackContractMessage = "Feedback response does not match the agreed contract";
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const rfc3339Pattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && uuidPattern.test(value);
}

function isRfc3339(value: unknown): value is string {
  return typeof value === "string" && rfc3339Pattern.test(value) && Number.isFinite(Date.parse(value));
}

function isRating(value: unknown): value is FeedbackRatingApi {
  return value === "helpful" || value === "not_helpful";
}

export function parseFeedback(value: unknown): FeedbackApi {
  if (
    !isRecord(value) ||
    !isUuid(value.id) ||
    !isUuid(value.message_id) ||
    !isRating(value.rating) ||
    !(typeof value.reason === "string" || value.reason === null) ||
    !isRfc3339(value.created_at) ||
    !isRfc3339(value.updated_at)
  ) {
    throw new Error(invalidFeedbackContractMessage);
  }

  return {
    id: value.id,
    message_id: value.message_id,
    rating: value.rating,
    reason: value.reason,
    created_at: value.created_at,
    updated_at: value.updated_at,
  };
}

export const feedbackApi = {
  submit: async (messageId: string, input: SubmitFeedbackRequestApi): Promise<FeedbackApi> => {
    const payload = await request<unknown>(`/messages/${encodeURIComponent(messageId)}/feedback`, {
      method: "POST",
      body: input,
    });

    return parseFeedback(payload);
  },
};
