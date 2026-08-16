import type { CitationApi } from "@/features/citation/api-types";
import type { FeedbackApi, FeedbackRatingApi } from "@/features/feedback/api-types";

export type { CitationApi } from "@/features/citation/api-types";
export type { FeedbackApi, FeedbackRatingApi } from "@/features/feedback/api-types";

export type ConversationStatusApi = "active" | "archived";

export type MessageRoleApi = "user" | "assistant";

export type MessageStatusApi = "pending" | "streaming" | "completed" | "failed" | "cancelled";

export type MessageResultTypeApi =
  | "answered"
  | "refused_no_scope"
  | "refused_no_evidence"
  | "needs_clarification"
  | "degraded"
  | "failed";

export type ConversationApi = {
  id: string;
  title: string | null;
  status: ConversationStatusApi;
  knowledge_base_scope: string[];
  created_at: string;
  updated_at: string;
};

export type ConversationSummaryApi = {
  id: string;
  title: string | null;
  status: ConversationStatusApi;
  created_at: string;
  updated_at: string;
};

export type MessageDetailApi = {
  id: string;
  ordinal: number;
  role: MessageRoleApi;
  content: string;
  status: MessageStatusApi;
  result_type: MessageResultTypeApi | null;
  trace_id: string;
  llm_model: string | null;
  citations: CitationApi[];
  my_feedback: FeedbackApi | null;
  created_at: string;
};

export type ConversationDetailApi = ConversationApi & {
  messages: MessageDetailApi[];
};

export type CreateConversationRequestApi = {
  title?: string;
  knowledge_base_ids?: string[];
};

export type StreamMessageRequestApi = {
  query: string;
  knowledge_base_ids?: string[];
};

export type ListConversationsResponseApi = {
  items: ConversationSummaryApi[];
};

export type StreamStageApi = "retrieving" | "reranking" | "generating" | "validating" | "degraded";

export type StatusEventApi = {
  stage: StreamStageApi;
  detail?: string;
};

export type DeltaEventApi = {
  text: string;
};

export type CompletedEventApi = {
  message_id: string;
  answer: string;
  citations: CitationApi[];
  result_type: "answered" | "degraded";
  trace_id: string;
};

export type RefusalEventApi = {
  message_id: string;
  result_type: "refused_no_scope" | "refused_no_evidence" | "needs_clarification" | "failed";
  message: string;
  trace_id: string;
};

export type ErrorEventApi = {
  code: string;
  message: string;
  trace_id: string;
};

export type StreamEventApi =
  | { event: "status"; data: StatusEventApi }
  | { event: "delta"; data: DeltaEventApi }
  | { event: "completed"; data: CompletedEventApi }
  | { event: "refusal"; data: RefusalEventApi }
  | { event: "error"; data: ErrorEventApi };

export type StreamHandlers = {
  onStatus: (stage: StreamStageApi, detail?: string) => void;
  onDelta: (text: string) => void;
};

export type StreamResultApi =
  | { outcome: "completed"; event: CompletedEventApi }
  | { outcome: "refusal"; event: RefusalEventApi }
  | { outcome: "error"; event: ErrorEventApi }
  | { outcome: "aborted" };
