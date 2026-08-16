import type { FeedbackApi } from "@/features/feedback/api-types";
import type { CitationViewModel } from "@/features/citation/view-models";

export type ChatMessageTone = "neutral" | "info" | "success" | "warning" | "danger";

export type ChatMessageViewModel = {
  uiKey: string;
  role: "user" | "assistant";
  content: string;
  /** Status banner for assistant messages: stage text, result-type label, etc. */
  statusLabel: string | null;
  statusTone: ChatMessageTone | null;
  traceId: string | null;
  llmModelLabel: string | null;
  errorMessage: string | null;
  citations: CitationViewModel[];
  feedback: FeedbackApi | null;
  retry: { enabled: boolean; query: string; label: string } | null;
  streaming: boolean;
  canGiveFeedback: boolean;
  createdAtLabel: string | null;
};

export type ChatConversationSummaryViewModel = {
  uiKey: string;
  titleText: string;
  updatedAtLabel: string;
};
