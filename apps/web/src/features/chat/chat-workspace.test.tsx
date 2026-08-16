import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";

import { ChatWorkspace } from "./chat-workspace";

const { refreshSessionMock, knowledgeBaseListMock, conversationCreateMock, conversationListMock, conversationGetMock, streamMessageMock, feedbackSubmitMock } =
  vi.hoisted(() => ({
    refreshSessionMock: vi.fn(),
    knowledgeBaseListMock: vi.fn(),
    conversationCreateMock: vi.fn(),
    conversationListMock: vi.fn(),
    conversationGetMock: vi.fn(),
    streamMessageMock: vi.fn(),
    feedbackSubmitMock: vi.fn(),
  }));

vi.mock("@/features/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/features/auth")>();
  return { ...actual, useAuth: () => ({ refreshSession: refreshSessionMock }) };
});

vi.mock("@/features/knowledge-base", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/features/knowledge-base")>();
  return { ...actual, knowledgeBaseApi: { list: knowledgeBaseListMock } };
});

vi.mock("@/features/feedback", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/features/feedback")>();
  return { ...actual, feedbackApi: { submit: feedbackSubmitMock } };
});

vi.mock("@/features/chat/api", () => ({
  conversationApi: {
    create: conversationCreateMock,
    list: conversationListMock,
    get: conversationGetMock,
  },
  streamMessage: streamMessageMock,
}));

const kb1 = {
  id: "1dffcd8b-a824-438e-8a93-6d85bfb25531",
  name: "工程知识库",
  description: null,
  status: "active",
  member_role: "viewer",
  document_count: 3,
  member_count: 2,
  created_at: "2026-08-16T08:00:00Z",
  updated_at: "2026-08-16T08:00:00Z",
};

const kb2 = {
  id: "2eefcd8c-b935-4f9f-9b04-7e96c0c26642",
  name: "安全制度库",
  description: null,
  status: "active",
  member_role: "viewer",
  document_count: 5,
  member_count: 1,
  created_at: "2026-08-16T08:00:00Z",
  updated_at: "2026-08-16T08:00:00Z",
};

const createdConversation = {
  id: "6f2c3f1e-3f9a-4a1b-8f5e-3d1a0b1c2d3e",
  title: null,
  status: "active",
  knowledge_base_scope: [],
  created_at: "2026-08-16T11:00:00Z",
  updated_at: "2026-08-16T11:00:00Z",
};

const citation = {
  evidence_id: "E1",
  original_filename: "KnowledgeOS 技术方案.pdf",
  document_version: 1,
  section_path: ["安全设计"],
  page_number: 8,
  title: null,
  chunk_snapshot: "租户隔离由 API 层根据当前用户会话动态计算。",
  ordinal: 0,
};

const fullDetail = {
  ...createdConversation,
  messages: [
    {
      id: "msg-user-1",
      ordinal: 0,
      role: "user",
      content: "如何处理租户隔离？",
      status: "completed",
      result_type: null,
      trace_id: "trace-user",
      llm_model: null,
      citations: [],
      my_feedback: null,
      created_at: "2026-08-16T11:00:00Z",
    },
    {
      id: "msg-assistant-1",
      ordinal: 1,
      role: "assistant",
      content: "租户隔离在 API 层完成。[E1]",
      status: "completed",
      result_type: "answered",
      trace_id: "trace-answer",
      llm_model: "deepseek-chat",
      citations: [citation],
      my_feedback: null,
      created_at: "2026-08-16T11:01:00Z",
    },
  ],
};

function renderWorkspace() {
  render(<ChatWorkspace />);
}

async function ask(question: string) {
  fireEvent.change(screen.getByRole("textbox", { name: "问题" }), { target: { value: question } });
  fireEvent.click(screen.getByRole("button", { name: "发送问题" }));
}

beforeEach(() => {
  vi.clearAllMocks();
  knowledgeBaseListMock.mockResolvedValue({ items: [kb1, kb2] });
  conversationListMock.mockResolvedValue({ items: [] });
  conversationGetMock.mockResolvedValue({ ...createdConversation, messages: [] });
  conversationCreateMock.mockResolvedValue(createdConversation);
  streamMessageMock.mockReset();
  feedbackSubmitMock.mockResolvedValue({
    id: "9d0f2b1a-4c6e-4b8a-9d5f-2e1a0b3c4d5e",
    message_id: "msg-assistant-1",
    rating: "helpful",
    reason: null,
    created_at: "2026-08-16T11:02:00Z",
    updated_at: "2026-08-16T11:02:00Z",
  });
});

afterEach(() => {
  cleanup();
});

describe("ChatWorkspace empty and error states", () => {
  it("shows the empty state and composer when there are no conversations", async () => {
    renderWorkspace();

    expect(await screen.findByText("开始你的第一次问答")).toBeTruthy();
    expect(screen.getByText("向企业资料提问")).toBeTruthy();
  });

  it("shows an error banner when conversation creation fails", async () => {
    conversationCreateMock.mockRejectedValue(new ApiError("会话创建失败", 500));
    renderWorkspace();

    await screen.findByText("开始你的第一次问答");
    await ask("如何申请预算？");

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("会话创建失败，请稍后重试。");
    expect(conversationCreateMock).toHaveBeenCalledTimes(1);
  });

  it("refreshes the session on a 401 during creation", async () => {
    conversationCreateMock.mockRejectedValue(new ApiError("unauthorized", 401));
    renderWorkspace();

    await screen.findByText("开始你的第一次问答");
    await ask("如何申请预算？");

    await waitFor(() => expect(refreshSessionMock).toHaveBeenCalled());
  });
});

describe("ChatWorkspace streaming", () => {
  it("creates a conversation on first ask and renders the streamed answer with citations", async () => {
    conversationGetMock.mockResolvedValue(fullDetail);
    streamMessageMock.mockImplementation((_id, _input, handlers) => {
      handlers.onStatus("retrieving");
      handlers.onDelta("租户隔离");
      handlers.onDelta("在 API 层完成。[E1]");
      return Promise.resolve({
        outcome: "completed",
        event: {
          message_id: "msg-assistant-1",
          answer: "租户隔离在 API 层完成。[E1]",
          citations: [citation],
          result_type: "answered",
          trace_id: "trace-answer",
        },
      });
    });

    renderWorkspace();
    await screen.findByText("开始你的第一次问答");
    await ask("如何处理租户隔离？");

    expect(await screen.findByText("如何处理租户隔离？")).toBeTruthy();
    expect(conversationCreateMock).toHaveBeenCalledWith({ knowledge_base_ids: [] });

    expect(await screen.findByText(/租户隔离在 API 层完成/)).toBeTruthy();
    expect(await screen.findByText("来源（1）")).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看来源 E1" })).toBeTruthy();
    expect(screen.getByText("本次回答编号 trace-answer")).toBeTruthy();
    expect(screen.getByRole("button", { name: "有帮助" })).toBeTruthy();
  });

  it("renders a refusal with a safe message and result banner", async () => {
    conversationGetMock.mockResolvedValue({
      ...createdConversation,
      messages: [
        {
          id: "msg-user-1",
          ordinal: 0,
          role: "user",
          content: "如何申请预算？",
          status: "completed",
          result_type: null,
          trace_id: "trace-user",
          llm_model: null,
          citations: [],
          my_feedback: null,
          created_at: "2026-08-16T11:00:00Z",
        },
        {
          id: "msg-refusal-1",
          ordinal: 1,
          role: "assistant",
          content: "当前已授权知识库中没有足以支持该问题的有效资料",
          status: "completed",
          result_type: "refused_no_evidence",
          trace_id: "trace-refusal",
          llm_model: null,
          citations: [],
          my_feedback: null,
          created_at: "2026-08-16T11:01:00Z",
        },
      ],
    });
    streamMessageMock.mockResolvedValue({
      outcome: "refusal",
      event: {
        message_id: "msg-refusal-1",
        result_type: "refused_no_evidence",
        message: "当前已授权知识库中没有足以支持该问题的有效资料",
        trace_id: "trace-refusal",
      },
    });

    renderWorkspace();
    await screen.findByText("开始你的第一次问答");
    await ask("如何申请预算？");

    expect(await screen.findByText("拒答 · 无足够证据")).toBeTruthy();
    expect(screen.getByText(/没有足以支持该问题的有效资料/)).toBeTruthy();
  });

  it("renders a stream error with the safe message, trace id and retry", async () => {
    streamMessageMock.mockResolvedValue({
      outcome: "error",
      event: { code: "rag_unavailable", message: "排序服务暂时不可用", trace_id: "trace-error" },
    });

    renderWorkspace();
    await screen.findByText("开始你的第一次问答");
    await ask("如何申请预算？");

    expect(await screen.findByText("回答失败")).toBeTruthy();
    expect(screen.getByText("排序服务暂时不可用")).toBeTruthy();
    expect(screen.getByText("本次回答编号 trace-error")).toBeTruthy();
    expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();
  });

  it("cancels an in-flight stream, marks it stopped and reconciles the persisted cancelled message", async () => {
    const cancelledDetail = {
      ...createdConversation,
      messages: [
        {
          id: "msg-user-1",
          ordinal: 0,
          role: "user",
          content: "如何处理租户隔离？",
          status: "completed",
          result_type: null,
          trace_id: "trace-user",
          llm_model: null,
          citations: [],
          my_feedback: null,
          created_at: "2026-08-16T11:00:00Z",
        },
        {
          id: "msg-assistant-1",
          ordinal: 1,
          role: "assistant",
          content: "部分已生成内容",
          status: "cancelled",
          result_type: null,
          trace_id: "trace-user",
          llm_model: null,
          citations: [],
          my_feedback: null,
          created_at: "2026-08-16T11:01:00Z",
        },
      ],
    };
    conversationGetMock.mockResolvedValue(cancelledDetail);

    streamMessageMock.mockImplementation((_id, _input, handlers, signal) => {
      handlers.onDelta("部分已生成内容");
      return new Promise((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("The operation was aborted.", "AbortError")));
      });
    });

    renderWorkspace();
    await screen.findByText("开始你的第一次问答");
    await ask("如何处理租户隔离？");

    expect(await screen.findByText("部分已生成内容")).toBeTruthy();

    fireEvent.click(await screen.findByRole("button", { name: "停止生成" }));

    // Immediately marks the pending answer as stopped, keeping partial content + retry.
    expect(await screen.findByText("已停止生成")).toBeTruthy();
    expect(screen.getByText("部分已生成内容")).toBeTruthy();
    expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();

    // The stop button flips back to submit, so the user can ask again immediately.
    expect(screen.queryByRole("button", { name: "停止生成" })).toBeNull();
    expect(screen.getByRole("button", { name: "发送问题" })).toBeTruthy();

    // After the reconcile delay, the persisted cancelled message is fetched and
    // still rendered as stopped (pending state is cleared).
    await waitFor(() => expect(conversationGetMock).toHaveBeenCalled());
    expect(await screen.findByText("已停止生成")).toBeTruthy();
    expect(screen.getByText("部分已生成内容")).toBeTruthy();
  });

  it("clears an unfinished answer when the scope changes", async () => {
    streamMessageMock.mockResolvedValue({
      outcome: "error",
      event: { code: "rag_unavailable", message: "排序服务暂时不可用", trace_id: "trace-error" },
    });

    renderWorkspace();
    await screen.findByText("开始你的第一次问答");
    await ask("如何申请预算？");

    expect(await screen.findByText("回答失败")).toBeTruthy();

    fireEvent.click(screen.getByRole("checkbox", { name: /工程知识库/ }));

    expect(screen.queryByText("回答失败")).toBeNull();
    expect(screen.queryByRole("button", { name: "重试" })).toBeNull();
  });

  it("retries a failed answer with the same query", async () => {
    conversationGetMock.mockResolvedValue({
      ...createdConversation,
      messages: [
        {
          id: "msg-user-1",
          ordinal: 0,
          role: "user",
          content: "如何申请预算？",
          status: "completed",
          result_type: null,
          trace_id: "trace-user",
          llm_model: null,
          citations: [],
          my_feedback: null,
          created_at: "2026-08-16T11:00:00Z",
        },
        {
          id: "msg-assistant-1",
          ordinal: 1,
          role: "assistant",
          content: "完整答案",
          status: "completed",
          result_type: "answered",
          trace_id: "trace-answer",
          llm_model: "deepseek-chat",
          citations: [],
          my_feedback: null,
          created_at: "2026-08-16T11:01:00Z",
        },
      ],
    });
    streamMessageMock
      .mockResolvedValueOnce({
        outcome: "error",
        event: { code: "rag_unavailable", message: "排序服务暂时不可用", trace_id: "trace-error" },
      })
      .mockResolvedValueOnce({
        outcome: "completed",
        event: {
          message_id: "msg-assistant-1",
          answer: "完整答案",
          citations: [],
          result_type: "answered",
          trace_id: "trace-answer",
        },
      });

    renderWorkspace();
    await screen.findByText("开始你的第一次问答");
    await ask("如何申请预算？");

    expect(await screen.findByText("回答失败")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "重试" }));

    expect(streamMessageMock).toHaveBeenCalledTimes(2);
    expect(streamMessageMock.mock.calls[1][1]).toMatchObject({ query: "如何申请预算？" });
    expect(await screen.findByText("完整答案")).toBeTruthy();
  });
});

describe("ChatWorkspace feedback", () => {
  it("submits feedback for a completed answer", async () => {
    conversationGetMock.mockResolvedValue(fullDetail);
    streamMessageMock.mockResolvedValue({
      outcome: "completed",
      event: {
        message_id: "msg-assistant-1",
        answer: "租户隔离在 API 层完成。",
        citations: [citation],
        result_type: "answered",
        trace_id: "trace-answer",
      },
    });

    renderWorkspace();
    await screen.findByText("开始你的第一次问答");
    await ask("如何处理租户隔离？");

    fireEvent.click(await screen.findByRole("button", { name: "有帮助" }));
    fireEvent.click(screen.getByRole("button", { name: "提交反馈" }));

    await waitFor(() =>
      expect(feedbackSubmitMock).toHaveBeenCalledWith("msg-assistant-1", { rating: "helpful", reason: "" }),
    );
    expect(await screen.findByText(/已提交反馈：有帮助/)).toBeTruthy();
  });
});

describe("ChatWorkspace conversation management", () => {
  it("auto-selects the newest conversation and renders its messages", async () => {
    conversationListMock.mockResolvedValue({
      items: [
        {
          id: "6f2c3f1e-3f9a-4a1b-8f5e-3d1a0b1c2d3e",
          title: "关于租户隔离的问题",
          status: "active",
          created_at: "2026-08-16T10:00:00Z",
          updated_at: "2026-08-16T11:00:00Z",
        },
      ],
    });
    conversationGetMock.mockResolvedValue(fullDetail);

    renderWorkspace();

    expect(await screen.findByText("如何处理租户隔离？")).toBeTruthy();
    expect(screen.getByRole("button", { name: /关于租户隔离的问题/ })).toBeTruthy();
    expect(conversationGetMock).toHaveBeenCalledWith("6f2c3f1e-3f9a-4a1b-8f5e-3d1a0b1c2d3e");
  });

  it("creates a new conversation via the sidebar button", async () => {
    renderWorkspace();
    await screen.findByText("开始你的第一次问答");

    fireEvent.click(screen.getByRole("button", { name: "新建会话" }));

    await waitFor(() => expect(conversationCreateMock).toHaveBeenCalledWith({ knowledge_base_ids: [] }));
  });
});
