import { describe, expect, it } from "vitest";

import type { MessageDetailApi } from "./api-types";
import {
  formatTimestamp,
  mapConversationToSummaryViewModel,
  mapMessageToViewModel,
  mapResultTypeToBanner,
  mapStageToLabel,
} from "./mappers";

const userMessage: MessageDetailApi = {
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

const assistantMessage: MessageDetailApi = {
  id: "c3d4e5f6-7a8b-4c9d-0e1f-2a3b4c5d6e7f",
  ordinal: 1,
  role: "assistant",
  content: "租户隔离在 API 层完成。[E1]",
  status: "completed",
  result_type: "answered",
  trace_id: "trace-answer-001",
  llm_model: "deepseek-chat",
  citations: [
    {
      evidence_id: "E1",
      original_filename: "KnowledgeOS 技术方案.pdf",
      document_version: 1,
      section_path: ["安全设计"],
      page_number: 8,
      title: null,
      chunk_snapshot: "租户隔离由 API 层动态计算。",
      ordinal: 0,
    },
  ],
  my_feedback: null,
  created_at: "2026-08-16T10:02:00Z",
};

describe("chat mappers", () => {
  it("maps a stage to a label", () => {
    expect(mapStageToLabel("retrieving")).toBe("正在检索证据…");
    expect(mapStageToLabel("degraded")).toBe("检索通道降级，继续处理…");
  });

  it("maps result types to banners", () => {
    expect(mapResultTypeToBanner("answered")).toBeNull();
    expect(mapResultTypeToBanner(null)).toBeNull();
    expect(mapResultTypeToBanner("refused_no_evidence")).toEqual({ label: "拒答 · 无足够证据", tone: "warning" });
    expect(mapResultTypeToBanner("failed")).toEqual({ label: "回答失败", tone: "danger" });
  });

  it("maps a completed answered assistant message without a banner", () => {
    const viewModel = mapMessageToViewModel(assistantMessage);

    expect(viewModel.uiKey).toBe(assistantMessage.id);
    expect(viewModel.statusLabel).toBeNull();
    expect(viewModel.canGiveFeedback).toBe(true);
    expect(viewModel.citations).toHaveLength(1);
    expect(viewModel.citations[0]).toMatchObject({
      evidenceId: "E1",
      sourceLabel: "KnowledgeOS 技术方案.pdf",
      versionLabel: "v1",
      locationLabel: "安全设计 · 第 8 页",
    });
    expect(viewModel.traceId).toBe("trace-answer-001");
    expect(viewModel.retry).toBeNull();
  });

  it("never enables feedback for user messages", () => {
    expect(mapMessageToViewModel(userMessage).canGiveFeedback).toBe(false);
  });

  it("marks failed assistant messages with a retry when a query is provided", () => {
    const failed: MessageDetailApi = {
      ...assistantMessage,
      status: "failed",
      result_type: "failed",
      content: "回答失败。",
      citations: [],
      my_feedback: null,
    };

    const withQuery = mapMessageToViewModel(failed, "如何处理租户隔离？");
    expect(withQuery.statusLabel).toBe("回答失败");
    expect(withQuery.statusTone).toBe("danger");
    expect(withQuery.retry).toEqual({ enabled: true, query: "如何处理租户隔离？", label: "回答失败，可重试" });
    expect(withQuery.canGiveFeedback).toBe(false);

    expect(mapMessageToViewModel(failed).retry).toBeNull();
  });

  it("does not offer a retry for user-cancelled messages", () => {
    const cancelled: MessageDetailApi = {
      ...assistantMessage,
      status: "cancelled",
      result_type: null,
      content: "部分已生成内容",
      citations: [],
      my_feedback: null,
    };

    const viewModel = mapMessageToViewModel(cancelled, "如何处理租户隔离？");
    expect(viewModel.statusLabel).toBe("已停止生成");
    expect(viewModel.retry).toBeNull();
  });

  it("maps a conversation summary view model", () => {
    const viewModel = mapConversationToSummaryViewModel({
      id: "6f2c3f1e-3f9a-4a1b-8f5e-3d1a0b1c2d3e",
      title: null,
      status: "active",
      created_at: "2026-08-16T10:00:00Z",
      updated_at: "2026-08-16T10:05:00Z",
    });

    expect(viewModel).toMatchObject({ uiKey: "6f2c3f1e-3f9a-4a1b-8f5e-3d1a0b1c2d3e", titleText: "未命名会话" });
    expect(viewModel.updatedAtLabel.length).toBeGreaterThan(0);
  });

  it("formats ISO timestamps and returns empty for invalid ones", () => {
    expect(formatTimestamp("2026-08-16T10:05:00Z")).toBeTruthy();
    expect(formatTimestamp("not-a-date")).toBe("");
  });
});
