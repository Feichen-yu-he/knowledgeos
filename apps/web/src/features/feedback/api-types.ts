export type FeedbackRatingApi = "helpful" | "not_helpful";

export type FeedbackApi = {
  id: string;
  message_id: string;
  rating: FeedbackRatingApi;
  reason: string | null;
  created_at: string;
  updated_at: string;
};

export type SubmitFeedbackRequestApi = {
  rating: FeedbackRatingApi;
  reason?: string;
};
