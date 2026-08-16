import { ApiError, createUrl, readResponseBody, request } from "@/lib/api/client";

import { parseFeedback } from "@/features/feedback/api";

import type { CitationApi } from "@/features/citation/api-types";
import type { FeedbackApi } from "@/features/feedback/api-types";

import type {
  CompletedEventApi,
  ConversationApi,
  ConversationDetailApi,
  ConversationSummaryApi,
  CreateConversationRequestApi,
  DeltaEventApi,
  ErrorEventApi,
  ListConversationsResponseApi,
  MessageDetailApi,
  MessageResultTypeApi,
  RefusalEventApi,
  StatusEventApi,
  StreamEventApi,
  StreamHandlers,
  StreamMessageRequestApi,
  StreamResultApi,
} from "./api-types";

import { readSseStream } from "./sse-parser";

const invalidConversationContractMessage = "Conversation response does not match the agreed contract";
const invalidStreamContractMessage = "Answer stream does not match the agreed contract";
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const rfc3339Pattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && uuidPattern.test(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isRfc3339(value: unknown): value is string {
  return typeof value === "string" && rfc3339Pattern.test(value) && Number.isFinite(Date.parse(value));
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isUuidArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(isUuid);
}

function extractErrorMessage(payload: unknown, fallbackStatus: number): string {
  if (!isRecord(payload)) {
    return `请求失败（HTTP ${fallbackStatus}）。`;
  }

  if (typeof payload.message === "string" && payload.message.trim()) {
    return payload.message;
  }

  if (typeof payload.detail === "string" && payload.detail.trim()) {
    return payload.detail;
  }

  if (Array.isArray(payload.detail)) {
    const parts = payload.detail
      .filter(isRecord)
      .map((item) => item.msg)
      .filter((msg): msg is string => typeof msg === "string" && msg.trim().length > 0);
    if (parts.length > 0) {
      return parts.join("；");
    }
  }

  return `请求失败（HTTP ${fallbackStatus}）。`;
}

export function parseCitation(value: unknown): CitationApi {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.evidence_id) ||
    !(typeof value.original_filename === "string" || value.original_filename === null) ||
    !isPositiveInteger(value.document_version) ||
    !(value.section_path === null || isStringArray(value.section_path)) ||
    !(value.page_number === null || isPositiveInteger(value.page_number)) ||
    !(typeof value.title === "string" || value.title === null) ||
    typeof value.chunk_snapshot !== "string" ||
    !isNonNegativeInteger(value.ordinal)
  ) {
    throw new Error(invalidConversationContractMessage);
  }

  return {
    evidence_id: value.evidence_id,
    original_filename: value.original_filename,
    document_version: value.document_version,
    section_path: value.section_path,
    page_number: value.page_number,
    title: value.title,
    chunk_snapshot: value.chunk_snapshot,
    ordinal: value.ordinal,
  };
}

function isMessageResultType(value: unknown): value is MessageResultTypeApi {
  return (
    value === "answered" ||
    value === "refused_no_scope" ||
    value === "refused_no_evidence" ||
    value === "needs_clarification" ||
    value === "degraded" ||
    value === "failed"
  );
}

export function parseMessageDetail(value: unknown): MessageDetailApi {
  if (
    !isRecord(value) ||
    !isUuid(value.id) ||
    !isNonNegativeInteger(value.ordinal) ||
    (value.role !== "user" && value.role !== "assistant") ||
    typeof value.content !== "string" ||
    (value.status !== "pending" &&
      value.status !== "streaming" &&
      value.status !== "completed" &&
      value.status !== "failed" &&
      value.status !== "cancelled") ||
    !(value.result_type === null || isMessageResultType(value.result_type)) ||
    !isNonEmptyString(value.trace_id) ||
    !(typeof value.llm_model === "string" || value.llm_model === null) ||
    !Array.isArray(value.citations) ||
    !value.citations.every((citation) => {
      try {
        parseCitation(citation);
        return true;
      } catch {
        return false;
      }
    }) ||
    !(value.my_feedback === null || parseFeedback(value.my_feedback)) ||
    !isRfc3339(value.created_at)
  ) {
    throw new Error(invalidConversationContractMessage);
  }

  return {
    id: value.id,
    ordinal: value.ordinal,
    role: value.role,
    content: value.content,
    status: value.status,
    result_type: value.result_type,
    trace_id: value.trace_id,
    llm_model: value.llm_model,
    citations: value.citations.map(parseCitation),
    my_feedback: value.my_feedback === null ? null : parseFeedback(value.my_feedback),
    created_at: value.created_at,
  };
}

function parseConversationBase(value: unknown, requireScope: boolean): ConversationApi {
  if (
    !isRecord(value) ||
    !isUuid(value.id) ||
    !(typeof value.title === "string" || value.title === null) ||
    (value.status !== "active" && value.status !== "archived") ||
    (requireScope && !isUuidArray(value.knowledge_base_scope)) ||
    !isRfc3339(value.created_at) ||
    !isRfc3339(value.updated_at)
  ) {
    throw new Error(invalidConversationContractMessage);
  }

  return {
    id: value.id,
    title: value.title,
    status: value.status,
    knowledge_base_scope: requireScope ? (value.knowledge_base_scope as string[]) : [],
    created_at: value.created_at,
    updated_at: value.updated_at,
  };
}

export function parseConversation(value: unknown): ConversationApi {
  return parseConversationBase(value, true);
}

export function parseConversationSummary(value: unknown): ConversationSummaryApi {
  const base = parseConversationBase(value, false);

  return {
    id: base.id,
    title: base.title,
    status: base.status,
    created_at: base.created_at,
    updated_at: base.updated_at,
  };
}

export function parseListConversationsResponse(value: unknown): ListConversationsResponseApi {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new Error(invalidConversationContractMessage);
  }

  return { items: value.items.map(parseConversationSummary) };
}

export function parseConversationDetail(value: unknown): ConversationDetailApi {
  if (!isRecord(value) || !Array.isArray(value.messages)) {
    throw new Error(invalidConversationContractMessage);
  }

  const base = parseConversationBase(value, true);

  return {
    ...base,
    messages: value.messages.map(parseMessageDetail),
  };
}

function parseStatusEvent(value: unknown): StatusEventApi {
  if (
    !isRecord(value) ||
    (value.stage !== "retrieving" &&
      value.stage !== "reranking" &&
      value.stage !== "generating" &&
      value.stage !== "validating" &&
      value.stage !== "degraded") ||
    !(value.detail === undefined || typeof value.detail === "string")
  ) {
    throw new Error(invalidStreamContractMessage);
  }

  return value.detail === undefined
    ? { stage: value.stage }
    : { stage: value.stage, detail: value.detail };
}

function parseDeltaEvent(value: unknown): DeltaEventApi {
  if (!isRecord(value) || typeof value.text !== "string") {
    throw new Error(invalidStreamContractMessage);
  }

  return { text: value.text };
}

function parseCompletedEvent(value: unknown): CompletedEventApi {
  if (
    !isRecord(value) ||
    !isUuid(value.message_id) ||
    typeof value.answer !== "string" ||
    !Array.isArray(value.citations) ||
    !value.citations.every((citation) => {
      try {
        parseCitation(citation);
        return true;
      } catch {
        return false;
      }
    }) ||
    (value.result_type !== "answered" && value.result_type !== "degraded") ||
    !isNonEmptyString(value.trace_id)
  ) {
    throw new Error(invalidStreamContractMessage);
  }

  return {
    message_id: value.message_id,
    answer: value.answer,
    citations: value.citations.map(parseCitation),
    result_type: value.result_type,
    trace_id: value.trace_id,
  };
}

function parseRefusalEvent(value: unknown): RefusalEventApi {
  if (
    !isRecord(value) ||
    !isUuid(value.message_id) ||
    (value.result_type !== "refused_no_scope" &&
      value.result_type !== "refused_no_evidence" &&
      value.result_type !== "needs_clarification" &&
      value.result_type !== "failed") ||
    typeof value.message !== "string" ||
    !isNonEmptyString(value.trace_id)
  ) {
    throw new Error(invalidStreamContractMessage);
  }

  return {
    message_id: value.message_id,
    result_type: value.result_type,
    message: value.message,
    trace_id: value.trace_id,
  };
}

function parseErrorEvent(value: unknown): ErrorEventApi {
  if (
    !isRecord(value) ||
    typeof value.code !== "string" ||
    typeof value.message !== "string" ||
    !isNonEmptyString(value.trace_id)
  ) {
    throw new Error(invalidStreamContractMessage);
  }

  return { code: value.code, message: value.message, trace_id: value.trace_id };
}

export function parseSseEvent(eventName: string, dataJson: string): StreamEventApi {
  let data: unknown;
  try {
    data = JSON.parse(dataJson);
  } catch {
    throw new Error(invalidStreamContractMessage);
  }

  switch (eventName) {
    case "status":
      return { event: "status", data: parseStatusEvent(data) };
    case "delta":
      return { event: "delta", data: parseDeltaEvent(data) };
    case "completed":
      return { event: "completed", data: parseCompletedEvent(data) };
    case "refusal":
      return { event: "refusal", data: parseRefusalEvent(data) };
    case "error":
      return { event: "error", data: parseErrorEvent(data) };
    default:
      throw new Error(invalidStreamContractMessage);
  }
}

export const conversationApi = {
  create: async (input: CreateConversationRequestApi): Promise<ConversationApi> => {
    const payload = await request<unknown>("/conversations", {
      method: "POST",
      body: input,
    });

    return parseConversation(payload);
  },
  list: async (): Promise<ListConversationsResponseApi> => {
    const payload = await request<unknown>("/conversations", {
      method: "GET",
      cache: "no-store",
    });

    return parseListConversationsResponse(payload);
  },
  get: async (conversationId: string): Promise<ConversationDetailApi> => {
    const payload = await request<unknown>(`/conversations/${encodeURIComponent(conversationId)}`, {
      method: "GET",
      cache: "no-store",
    });

    return parseConversationDetail(payload);
  },
  delete: async (conversationId: string): Promise<void> => {
    await request<void>(`/conversations/${encodeURIComponent(conversationId)}`, {
      method: "DELETE",
    });
  },
};

export async function streamMessage(
  conversationId: string,
  input: StreamMessageRequestApi,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<StreamResultApi> {
  const response = await fetch(
    createUrl(`/conversations/${encodeURIComponent(conversationId)}/messages:stream`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
      credentials: "include",
      signal,
    },
  );

  if (!response.ok) {
    const payload = await readResponseBody(response);
    throw new ApiError(extractErrorMessage(payload, response.status), response.status, payload);
  }

  if (!response.body) {
    throw new ApiError("回答流不可用，请稍后重试。", response.status);
  }

  let terminal: StreamResultApi = { outcome: "aborted" };

  for await (const sse of readSseStream(response.body, signal)) {
    const parsed = parseSseEvent(sse.event, sse.data);

    switch (parsed.event) {
      case "status":
        handlers.onStatus(parsed.data.stage, parsed.data.detail);
        break;
      case "delta":
        handlers.onDelta(parsed.data.text);
        break;
      case "completed":
        terminal = { outcome: "completed", event: parsed.data };
        break;
      case "refusal":
        terminal = { outcome: "refusal", event: parsed.data };
        break;
      case "error":
        terminal = { outcome: "error", event: parsed.data };
        break;
    }
  }

  if (terminal.outcome === "aborted") {
    throw new ApiError("答案流意外中断，未收到完成事件，请重试。", 0);
  }

  return terminal;
}
