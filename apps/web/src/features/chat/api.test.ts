import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";

import {
  conversationApi,
  parseConversation,
  parseConversationDetail,
  parseConversationSummary,
  parseListConversationsResponse,
  parseMessageDetail,
  parseSseEvent,
  streamMessage,
} from "./api";
import type { CompletedEventApi, ConversationApi, ConversationDetailApi, ConversationSummaryApi, MessageDetailApi } from "./api-types";
import type { FeedbackApi } from "@/features/feedback/api-types";

const encoder = new TextEncoder();

const validCitation = {
  evidence_id: "E1",
  original_filename: "KnowledgeOS 技术方案.pdf",
  document_version: 1,
  section_path: ["安全设计"],
  page_number: 8,
  title: "KnowledgeOS 技术方案",
  chunk_snapshot: "租户隔离由 API 层根据当前用户会话动态计算。",
  ordinal: 0,
};

const validFeedback: FeedbackApi = {
  id: "9d0f2b1a-4c6e-4b8a-9d5f-2e1a0b3c4d5e",
  message_id: "a1b2c3d4-5e6f-4a7b-8c9d-0e1f2a3b4c5d",
  rating: "helpful",
  reason: null,
  created_at: "2026-08-16T10:06:00Z",
  updated_at: "2026-08-16T10:06:00Z",
};

const validUserMessage: MessageDetailApi = {
  id: "b2c3d4e5-6f7a-4b8c-9d0e-1f2a3b4c5d6e",
  ordinal: 0,
  role: "user",
  content: "如何处理租户隔离？",
  status: "completed",
  result_type: null,
  trace_id: "trace-user-001",
  llm_model: null,
  citations: [],
  my_feedback: null,
  created_at: "2026-08-16T10:00:00Z",
};

const validAssistantMessage: MessageDetailApi = {
  id: "c3d4e5f6-7a8b-4c9d-0e1f-2a3b4c5d6e7f",
  ordinal: 1,
  role: "assistant",
  content: "租户隔离在 API 层完成。[E1]",
  status: "completed",
  result_type: "answered",
  trace_id: "trace-answer-001",
  llm_model: "deepseek-chat",
  citations: [validCitation],
  my_feedback: validFeedback,
  created_at: "2026-08-16T10:02:00Z",
};

const validConversation: ConversationApi = {
  id: "6f2c3f1e-3f9a-4a1b-8f5e-3d1a0b1c2d3e",
  title: "关于租户隔离的问题",
  status: "active",
  knowledge_base_scope: ["1dffcd8b-a824-438e-8a93-6d85bfb25531"],
  created_at: "2026-08-16T10:00:00Z",
  updated_at: "2026-08-16T10:05:00Z",
};

function sseResponse(text: string): Response {
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(text));
        controller.close();
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("conversation contract parsing", () => {
  it("parses a valid conversation", () => {
    expect(parseConversation(validConversation)).toEqual(validConversation);
  });

  it("parses a conversation summary without a scope", () => {
    const { knowledge_base_scope: _scope, ...summary } = validConversation;
    expect(parseConversationSummary(summary)).toEqual(summary);
  });

  it("rejects a conversation summary with a non-uuid id", () => {
    const summary: ConversationSummaryApi = {
      id: "not-a-uuid",
      title: null,
      status: "active",
      created_at: "2026-08-16T10:00:00Z",
      updated_at: "2026-08-16T10:05:00Z",
    };

    expect(() => parseConversationSummary(summary)).toThrow("Conversation response does not match the agreed contract");
  });

  it("parses a conversation detail with messages", () => {
    const detail: ConversationDetailApi = { ...validConversation, messages: [validUserMessage, validAssistantMessage] };
    expect(parseConversationDetail(detail)).toEqual(detail);
  });

  it("rejects a message with an unknown status", () => {
    expect(() => parseMessageDetail({ ...validUserMessage, status: "exploded" } as unknown)).toThrow(
      "Conversation response does not match the agreed contract",
    );
  });

  it("rejects a message with an invalid result_type", () => {
    expect(() => parseMessageDetail({ ...validAssistantMessage, result_type: "unknown" } as unknown)).toThrow(
      "Conversation response does not match the agreed contract",
    );
  });

  it("rejects a citation missing the chunk snapshot", () => {
    const { chunk_snapshot: _snapshot, ...brokenCitation } = validCitation;
    expect(() => parseMessageDetail({ ...validAssistantMessage, citations: [brokenCitation] } as unknown)).toThrow(
      "Conversation response does not match the agreed contract",
    );
  });

  it("rejects a citation with a negative document version", () => {
    expect(() =>
      parseMessageDetail({ ...validAssistantMessage, citations: [{ ...validCitation, document_version: 0 }] } as unknown),
    ).toThrow("Conversation response does not match the agreed contract");
  });

  it("parses the list response", () => {
    const { knowledge_base_scope: _scope, ...summary } = validConversation;
    expect(parseListConversationsResponse({ items: [summary] })).toEqual({ items: [summary] });
  });
});

describe("sse event contract parsing", () => {
  it("parses a status event", () => {
    expect(parseSseEvent("status", '{"stage":"reranking"}')).toEqual({
      event: "status",
      data: { stage: "reranking" },
    });
  });

  it("parses a delta event", () => {
    expect(parseSseEvent("delta", '{"text":"租户隔离"}')).toEqual({ event: "delta", data: { text: "租户隔离" } });
  });

  it("parses a completed event", () => {
    const completed = {
      message_id: validAssistantMessage.id,
      answer: "租户隔离在 API 层完成。[E1]",
      citations: [validCitation],
      result_type: "answered",
      trace_id: "trace-answer-001",
    };
    expect(parseSseEvent("completed", JSON.stringify(completed))).toEqual({ event: "completed", data: completed });
  });

  it("rejects a completed event whose result_type is not answered/degraded", () => {
    expect(() =>
      parseSseEvent("completed", JSON.stringify({ ...validAssistantMessage, result_type: "refused_no_evidence" })),
    ).toThrow("Answer stream does not match the agreed contract");
  });

  it("parses a refusal event", () => {
    const refusal = {
      message_id: validAssistantMessage.id,
      result_type: "refused_no_evidence",
      message: "当前已授权知识库中没有足以支持该问题的有效资料",
      trace_id: "trace-refusal-001",
    };
    expect(parseSseEvent("refusal", JSON.stringify(refusal))).toEqual({ event: "refusal", data: refusal });
  });

  it("parses an error event", () => {
    expect(parseSseEvent("error", '{"code":"rag_unavailable","message":"排序服务暂时不可用","trace_id":"t1"}')).toEqual({
      event: "error",
      data: { code: "rag_unavailable", message: "排序服务暂时不可用", trace_id: "t1" },
    });
  });

  it("rejects an unknown event name", () => {
    expect(() => parseSseEvent("ping", '{"x":1}')).toThrow("Answer stream does not match the agreed contract");
  });

  it("rejects malformed JSON", () => {
    expect(() => parseSseEvent("delta", "{not json")).toThrow("Answer stream does not match the agreed contract");
  });
});

describe("streamMessage", () => {
  it("consumes an SSE body into handlers and the terminal result", async () => {
    const completed: CompletedEventApi = {
      message_id: validAssistantMessage.id,
      answer: "租户隔离在 API 层完成。[E1]",
      citations: [validCitation],
      result_type: "answered",
      trace_id: "trace-answer-001",
    };

    const body =
      'event: status\ndata: {"stage":"retrieving"}\n\n' +
      'event: delta\ndata: {"text":"租户隔离"}\n\n' +
      `event: completed\ndata: ${JSON.stringify(completed)}\n\n`;

    const fetchMock = vi.fn().mockResolvedValue(sseResponse(body));
    vi.stubGlobal("fetch", fetchMock);

    const onStatus = vi.fn();
    const onDelta = vi.fn();

    const result = await streamMessage("6f2c3f1e-3f9a-4a1b-8f5e-3d1a0b1c2d3e", { query: "隔离" }, { onStatus, onDelta });

    expect(fetchMock).toHaveBeenCalledOnce();
    expect(onStatus).toHaveBeenCalledWith("retrieving", undefined);
    expect(onDelta).toHaveBeenCalledWith("租户隔离");
    expect(result.outcome).toBe("completed");
    if (result.outcome === "completed") {
      expect(result.event.answer).toBe(completed.answer);
      expect(result.event.citations).toHaveLength(1);
    }
  });

  it("throws a safe error when the stream ends without a terminal event", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(sseResponse('event: status\ndata: {"stage":"retrieving"}\n\n')));

    await expect(streamMessage("6f2c3f1e-3f9a-4a1b-8f5e-3d1a0b1c2d3e", { query: "q" }, { onStatus: vi.fn(), onDelta: vi.fn() })).rejects.toMatchObject({
      message: expect.stringContaining("意外中断"),
    });
  });
});

describe("conversationApi", () => {
  it("creates a conversation and parses the response", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify(validConversation), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    await expect(
      conversationApi.create({ title: "关于租户隔离的问题", knowledge_base_ids: validConversation.knowledge_base_scope }),
    ).resolves.toEqual(validConversation);
  });

  it("throws ApiError with a message from the error body", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ code: "unauthorized", message: "会话不存在" }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    const error = await conversationApi.create({}).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    if (error instanceof ApiError) {
      expect(error.status).toBe(404);
      expect(error.message).toBe("会话不存在");
    }
  });
});
