import { mapCitationToViewModel } from "@/features/citation/mappers";

import type { StreamStageApi, ConversationSummaryApi, MessageDetailApi, MessageResultTypeApi } from "./api-types";
import type { ChatConversationSummaryViewModel, ChatMessageTone, ChatMessageViewModel } from "./view-models";

export const chatQueryMaxLength = 2000;

const dateTimeFormatter = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

export function formatTimestamp(value: string): string {
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? dateTimeFormatter.format(date) : "";
}

const stageLabels: Record<StreamStageApi, string> = {
  retrieving: "正在检索证据…",
  reranking: "正在重排证据…",
  generating: "正在生成回答…",
  validating: "正在校验引用…",
  degraded: "检索通道降级，继续处理…",
};

export function mapStageToLabel(stage: StreamStageApi): string {
  return stageLabels[stage];
}

const resultTypeBanners: Record<Exclude<MessageResultTypeApi, "answered">, { label: string; tone: ChatMessageTone }> = {
  degraded: { label: "已降级回答", tone: "warning" },
  refused_no_scope: { label: "拒答 · 无可用范围", tone: "warning" },
  refused_no_evidence: { label: "拒答 · 无足够证据", tone: "warning" },
  needs_clarification: { label: "需要澄清", tone: "warning" },
  failed: { label: "回答失败", tone: "danger" },
};

export function mapResultTypeToBanner(
  resultType: MessageResultTypeApi | null,
): { label: string; tone: ChatMessageTone } | null {
  if (resultType === null || resultType === "answered") {
    return null;
  }
  return resultTypeBanners[resultType];
}

export function mapMessageToViewModel(
  message: MessageDetailApi,
  retryQuery: string | null = null,
): ChatMessageViewModel {
  const resultBanner = mapResultTypeToBanner(message.result_type);

  let statusLabel = resultBanner?.label ?? null;
  let statusTone = resultBanner?.tone ?? null;

  if (message.status === "failed") {
    statusLabel = "回答失败";
    statusTone = "danger";
  } else if (message.status === "cancelled") {
    statusLabel = "已停止生成";
    statusTone = "neutral";
  } else if (message.status === "pending") {
    statusLabel = "等待回答…";
    statusTone = "info";
  } else if (message.status === "streaming") {
    statusLabel = "正在生成回答…";
    statusTone = "info";
  }

  const retryEnabled = message.role === "assistant" && (message.status === "failed" || message.status === "cancelled");

  return {
    uiKey: message.id,
    role: message.role,
    content: message.content,
    statusLabel,
    statusTone,
    traceId: message.trace_id,
    llmModelLabel: message.llm_model,
    errorMessage: null,
    citations: message.citations.map(mapCitationToViewModel),
    feedback: message.my_feedback,
    retry: retryEnabled && retryQuery ? { enabled: true, query: retryQuery } : null,
    streaming: message.status === "streaming",
    canGiveFeedback: message.role === "assistant" && message.status === "completed",
    createdAtLabel: formatTimestamp(message.created_at),
  };
}

export function mapConversationToSummaryViewModel(
  summary: ConversationSummaryApi,
): ChatConversationSummaryViewModel {
  return {
    uiKey: summary.id,
    titleText: summary.title ?? "未命名会话",
    updatedAtLabel: formatTimestamp(summary.updated_at),
  };
}
