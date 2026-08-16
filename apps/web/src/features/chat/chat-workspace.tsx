"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { mapCitationToViewModel } from "@/features/citation";
import { feedbackApi } from "@/features/feedback";
import type { FeedbackApi, FeedbackRatingApi } from "@/features/feedback/api-types";
import { knowledgeBaseApi, type KnowledgeBaseApiItem } from "@/features/knowledge-base";
import { ApiError } from "@/lib/api/client";
import { useAuth } from "@/features/auth";

import { conversationApi, streamMessage } from "./api";
import type {
  CitationApi,
  ConversationApi,
  ConversationDetailApi,
  ConversationSummaryApi,
  MessageResultTypeApi,
  StreamStageApi,
} from "./api-types";
import { Composer } from "./composer";
import { ConversationList } from "./conversation-list";
import {
  chatQueryMaxLength,
  mapConversationToSummaryViewModel,
  mapMessageToViewModel,
  mapResultTypeToBanner,
  mapStageToLabel,
} from "./mappers";
import { MessageTimeline } from "./message-timeline";
import type { ChatMessageTone, ChatMessageViewModel } from "./view-models";

type KnowledgeBaseLoadState = "loading" | "ready" | "error";
type ConversationListState = "loading" | "ready" | "error";
type DetailState = "idle" | "loading" | "ready" | "error";

type PendingAssistant = {
  uiKey: string;
  phase: "streaming" | "completed" | "cancelled" | "failed";
  userQuery: string;
  content: string;
  stage: StreamStageApi | null;
  traceId: string | null;
  errorMessage: string | null;
  messageId: string | null;
  resultType: MessageResultTypeApi | null;
  citations: CitationApi[];
  feedback: FeedbackApi | null;
  /** True when the stream dropped unexpectedly (network / proxy cut), vs an explicit server error. */
  interrupted: boolean;
};

let pendingSequence = 0;

function nextPendingKey(): string {
  pendingSequence += 1;
  return `pending-${pendingSequence}`;
}

// After aborting the stream the API needs a beat to persist the cancelled
// message before we reconcile the conversation detail.
const cancelReconcileDelayMs = 500;

function toConversationSummary(conversation: ConversationApi): ConversationSummaryApi {
  return {
    id: conversation.id,
    title: conversation.title,
    status: conversation.status,
    created_at: conversation.created_at,
    updated_at: conversation.updated_at,
  };
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function isApiStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

function getStreamErrorMessage(error: unknown): string {
  if (isApiStatus(error, 409)) {
    return "当前会话仍有未完成的回答，请稍候重试。";
  }
  if (isApiStatus(error, 400)) {
    return "所选知识库范围无效，请调整后重试。";
  }
  if (isApiStatus(error, 422)) {
    return "问题内容不符合要求，请修改后重试。";
  }
  if (error instanceof TypeError) {
    return "暂时无法连接问答服务，请检查网络后重试。";
  }
  if (error instanceof ApiError && error.status === 0 && error.message) {
    return error.message;
  }
  return "本次回答未完成，请稍后重试。";
}

function getSendErrorMessage(error: unknown): string {
  if (isApiStatus(error, 401)) {
    return "登录状态已失效，请重新登录。";
  }
  return "会话创建失败，请稍后重试。";
}

export function ChatWorkspace() {
  const { refreshSession } = useAuth();

  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseApiItem[]>([]);
  const [knowledgeBaseState, setKnowledgeBaseState] = useState<KnowledgeBaseLoadState>("loading");
  const [selectedKnowledgeBaseIds, setSelectedKnowledgeBaseIds] = useState<readonly string[]>([]);

  const [conversations, setConversations] = useState<ConversationSummaryApi[]>([]);
  const [conversationsState, setConversationsState] = useState<ConversationListState>("loading");

  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [activeDetail, setActiveDetail] = useState<ConversationDetailApi | null>(null);
  const [activeDetailState, setActiveDetailState] = useState<DetailState>("idle");

  const [query, setQuery] = useState("");
  const [queryError, setQueryError] = useState<string | null>(null);
  const [sendError, setSendError] = useState<string | null>(null);
  const [creatingConversation, setCreatingConversation] = useState(false);
  const [pending, setPending] = useState<PendingAssistant | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const activeConversationIdRef = useRef<string | null>(null);
  const cancelReconcileTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  function setActiveConversation(conversationId: string | null) {
    activeConversationIdRef.current = conversationId;
    setActiveConversationId(conversationId);
  }

  function abortInFlight() {
    abortRef.current?.abort();
    abortRef.current = null;
  }

  function markCancelled(conversationId: string) {
    setPending((current) => (current ? { ...current, phase: "cancelled" } : current));

    if (cancelReconcileTimerRef.current) {
      clearTimeout(cancelReconcileTimerRef.current);
    }
    cancelReconcileTimerRef.current = setTimeout(() => {
      cancelReconcileTimerRef.current = null;
      void reconcileDetail(conversationId);
    }, cancelReconcileDelayMs);
  }

  useEffect(() => {
    return () => {
      if (cancelReconcileTimerRef.current) {
        clearTimeout(cancelReconcileTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    let active = true;

    async function loadInitial() {
      try {
        const [kbResponse, conversationResponse] = await Promise.all([
          knowledgeBaseApi.list(),
          conversationApi.list(),
        ]);

        if (!active) {
          return;
        }

        setKnowledgeBases(kbResponse.items);
        setKnowledgeBaseState("ready");
        setConversations(conversationResponse.items);
        setConversationsState("ready");

        if (conversationResponse.items.length > 0) {
          const newest = conversationResponse.items[0];
          setActiveConversation(newest.id);
          setActiveDetailState("loading");

          try {
            const detail = await conversationApi.get(newest.id);
            if (active && activeConversationIdRef.current === newest.id) {
              setActiveDetail(detail);
              setActiveDetailState("ready");
            }
          } catch (error) {
            if (active && activeConversationIdRef.current === newest.id) {
              if (isApiStatus(error, 401)) {
                void refreshSession();
                return;
              }
              setActiveDetailState("error");
            }
          }
        }
      } catch (error) {
        if (!active) {
          return;
        }
        if (isApiStatus(error, 401)) {
          void refreshSession();
          return;
        }
        setKnowledgeBaseState("error");
        setConversationsState("error");
      }
    }

    void loadInitial();

    return () => {
      active = false;
    };
  }, [refreshSession]);

  async function reloadConversations() {
    try {
      const response = await conversationApi.list();
      setConversations(response.items);
      setConversationsState("ready");
    } catch (error) {
      if (isApiStatus(error, 401)) {
        await refreshSession();
      }
    }
  }

  async function reconcileDetail(conversationId: string) {
    try {
      const detail = await conversationApi.get(conversationId);
      if (activeConversationIdRef.current !== conversationId) {
        return;
      }
      setActiveDetail(detail);
      setActiveDetailState("ready");
      setPending((current) => (current && current.phase !== "streaming" ? null : current));
    } catch (error) {
      if (isApiStatus(error, 401)) {
        await refreshSession();
      }
    }
  }

  function handleSelectConversation(conversationId: string) {
    if (conversationId === activeConversationIdRef.current) {
      return;
    }

    abortInFlight();
    setPending(null);
    setActiveConversation(conversationId);
    setActiveDetail(null);
    setActiveDetailState("loading");

    conversationApi
      .get(conversationId)
      .then((detail) => {
        if (activeConversationIdRef.current !== conversationId) {
          return;
        }
        setActiveDetail(detail);
        setActiveDetailState("ready");
      })
      .catch((error: unknown) => {
        if (activeConversationIdRef.current !== conversationId) {
          return;
        }
        if (isApiStatus(error, 401)) {
          void refreshSession();
          return;
        }
        setActiveDetailState("error");
      });
  }

  async function handleCreateConversation() {
    abortInFlight();
    setPending(null);
    setSendError(null);

    try {
      setCreatingConversation(true);
      const created = await conversationApi.create({
        knowledge_base_ids: Array.from(new Set(selectedKnowledgeBaseIds)),
      });
      setActiveConversation(created.id);
      setActiveDetail({ ...created, messages: [] });
      setActiveDetailState("ready");
      setConversations((current) => [toConversationSummary(created), ...current]);
    } catch (error) {
      if (isApiStatus(error, 401)) {
        await refreshSession();
        return;
      }
      setSendError(getSendErrorMessage(error));
    } finally {
      setCreatingConversation(false);
    }
  }

  async function handleDeleteConversation(conversationId: string) {
    abortInFlight();
    setPending(null);
    setSendError(null);

    try {
      await conversationApi.delete(conversationId);
    } catch (error) {
      if (isApiStatus(error, 401)) {
        await refreshSession();
        return;
      }
      setSendError("会话删除失败，请稍后重试。");
      return;
    }

    setConversations((current) => current.filter((conversation) => conversation.id !== conversationId));

    if (activeConversationIdRef.current === conversationId) {
      setActiveConversation(null);
      setActiveDetail(null);
      setActiveDetailState("idle");
    }
  }

  async function handleSend(question: string, source: "composer" | "retry") {
    const normalized = question.trim();

    if (!normalized) {
      setQueryError("请输入问题。");
      return;
    }
    if (normalized.length > chatQueryMaxLength) {
      setQueryError(`问题不能超过 ${chatQueryMaxLength} 个字符。`);
      return;
    }
    if (pending?.phase === "streaming") {
      return;
    }

    setQueryError(null);
    setSendError(null);

    let conversationId = activeConversationIdRef.current;

    if (!conversationId) {
      try {
        setCreatingConversation(true);
        const created = await conversationApi.create({
          knowledge_base_ids: Array.from(new Set(selectedKnowledgeBaseIds)),
        });
        conversationId = created.id;
        setActiveConversation(created.id);
        setActiveDetail({ ...created, messages: [] });
        setActiveDetailState("ready");
        setConversations((current) => [toConversationSummary(created), ...current]);
      } catch (error) {
        if (isApiStatus(error, 401)) {
          await refreshSession();
          return;
        }
        setSendError(getSendErrorMessage(error));
        return;
      } finally {
        setCreatingConversation(false);
      }
    }

    if (source === "composer") {
      setQuery("");
    }

    await startStream(conversationId, normalized);
  }

  async function startStream(conversationId: string, question: string) {
    const controller = new AbortController();
    abortRef.current = controller;

    setPending({
      uiKey: nextPendingKey(),
      phase: "streaming",
      userQuery: question,
      content: "",
      stage: null,
      traceId: null,
      errorMessage: null,
      messageId: null,
      resultType: null,
      citations: [],
      feedback: null,
      interrupted: false,
    });

    try {
      const result = await streamMessage(
        conversationId,
        { query: question, knowledge_base_ids: Array.from(new Set(selectedKnowledgeBaseIds)) },
        {
          onStatus: (stage) => setPending((current) => (current ? { ...current, stage } : current)),
          onDelta: (text) => setPending((current) => (current ? { ...current, content: current.content + text } : current)),
        },
        controller.signal,
      );

      switch (result.outcome) {
        case "completed": {
          const event = result.event;
          setPending((current) =>
            current
              ? {
                  ...current,
                  phase: "completed",
                  messageId: event.message_id,
                  content: event.answer,
                  citations: event.citations,
                  resultType: event.result_type,
                  traceId: event.trace_id,
                }
              : current,
          );
          void reconcileDetail(conversationId);
          void reloadConversations();
          break;
        }
        case "refusal": {
          const event = result.event;
          setPending((current) =>
            current
              ? {
                  ...current,
                  phase: "completed",
                  messageId: event.message_id,
                  content: event.message,
                  resultType: event.result_type,
                  traceId: event.trace_id,
                  citations: [],
                }
              : current,
          );
          void reconcileDetail(conversationId);
          void reloadConversations();
          break;
        }
        case "error": {
          const event = result.event;
          setPending((current) =>
            current ? { ...current, phase: "failed", errorMessage: event.message, traceId: event.trace_id } : current,
          );
          break;
        }
        case "aborted":
          markCancelled(conversationId);
          break;
      }
    } catch (error) {
      if (isAbortError(error)) {
        markCancelled(conversationId);
        return;
      }
      if (isApiStatus(error, 401)) {
        await refreshSession();
        return;
      }
      const interrupted = error instanceof TypeError || (error instanceof ApiError && error.status === 0);
      setPending((current) =>
        current ? { ...current, phase: "failed", interrupted, errorMessage: getStreamErrorMessage(error) } : current,
      );
    } finally {
      abortRef.current = null;
    }
  }

  function handleCancel() {
    abortInFlight();
  }

  function handleRetry(question: string) {
    setPending(null);
    void handleSend(question, "retry");
  }

  function handleScopeChange(ids: readonly string[]) {
    setSelectedKnowledgeBaseIds(ids);
    if (pending && pending.phase !== "completed") {
      abortInFlight();
      setPending(null);
    }
  }

  async function handleSubmitFeedback(messageId: string, draft: { rating: FeedbackRatingApi; reason: string }) {
    const feedback = await feedbackApi.submit(messageId, draft);
    setActiveDetail((detail) =>
      detail
        ? { ...detail, messages: detail.messages.map((m) => (m.id === messageId ? { ...m, my_feedback: feedback } : m)) }
        : detail,
    );
    setPending((current) => (current && current.messageId === messageId ? { ...current, feedback } : current));
  }

  const timeline = useMemo(() => buildTimeline(activeDetail, pending), [activeDetail, pending]);

  const conversationViewModels = useMemo(
    () => conversations.map(mapConversationToSummaryViewModel),
    [conversations],
  );

  const hasAuthorizedKnowledgeBases = knowledgeBaseState === "ready" && knowledgeBases.length > 0;

  return (
    <div className="space-y-6">
      {sendError ? (
        <div className="rounded-xl border border-[#f3d6ae] bg-[#fffaf3] px-5 py-4 text-sm text-[#b54708]" role="alert">
          {sendError}
        </div>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[280px_minmax(0,1fr)]">
        <div className="hidden min-h-0 lg:block">
          <ConversationList
            items={conversationViewModels}
            activeConversationId={activeConversationId}
            loading={conversationsState === "loading"}
            onCreate={() => void handleCreateConversation()}
            onSelect={handleSelectConversation}
            onDelete={(conversationId) => void handleDeleteConversation(conversationId)}
          />
        </div>

        <div className="min-w-0 space-y-5">
          {knowledgeBaseState === "error" ? (
            <Panel title="授权知识库加载失败" description="暂时无法读取当前账号的授权知识库，请稍后重新进入工作台。" tone="warning" />
          ) : conversationsState === "error" ? (
            <Panel title="会话列表加载失败" description="暂时无法读取历史会话，请稍后重新进入工作台。" tone="warning" />
          ) : activeDetailState === "error" ? (
            <Panel
              title="会话加载失败"
              description="暂时无法读取该会话的消息，请选择其他会话或稍后重试。"
              tone="warning"
            />
          ) : activeDetailState === "loading" ? (
            <div className="rounded-xl border border-[#dce3ec] bg-white px-6 py-12 text-center" role="status">
              <span className="mx-auto block h-9 w-9 animate-spin rounded-full border-[3px] border-[#cfe7e5] border-t-[#0d8d88]" aria-hidden="true" />
              <p className="mt-4 text-sm font-medium text-[#42526b]">正在加载会话…</p>
            </div>
          ) : (
            <MessageTimeline
              messages={timeline}
              onSubmitFeedback={handleSubmitFeedback}
              onRetry={handleRetry}
            />
          )}

          {knowledgeBaseState === "error" ? null : (
            <Composer
              query={query}
              queryError={queryError}
              knowledgeBases={knowledgeBases}
              selectedKnowledgeBaseIds={selectedKnowledgeBaseIds}
              isKnowledgeBaseLoading={knowledgeBaseState === "loading"}
              hasAuthorizedKnowledgeBases={hasAuthorizedKnowledgeBases}
              isStreaming={pending?.phase === "streaming"}
              isDisabled={creatingConversation || conversationsState === "loading"}
              onQueryChange={(value) => {
                setQuery(value);
                setQueryError(null);
              }}
              onScopeChange={handleScopeChange}
              onSubmit={() => void handleSend(query, "composer")}
              onCancel={handleCancel}
            />
          )}
        </div>
      </div>
    </div>
  );
}

type PanelProps = {
  title: string;
  description: string;
  tone: "neutral" | "warning";
};

function Panel({ title, description, tone = "neutral" }: PanelProps) {
  const classNames = tone === "warning" ? "border-[#f3d6ae] bg-[#fffaf3]" : "border-[#dce3ec] bg-white";

  return (
    <div className={`rounded-xl border border-dashed px-6 py-12 text-center ${classNames}`} role={tone === "warning" ? "alert" : "status"}>
      <span className={`mx-auto grid h-10 w-10 place-items-center rounded-full text-sm font-semibold ${
        tone === "warning" ? "bg-[#fff0dc] text-[#b54708]" : "bg-[#edf7f6] text-[#08736f]"
      }`} aria-hidden="true">
        {tone === "warning" ? "!" : "?"}
      </span>
      <h3 className="mt-4 text-base font-semibold text-[#16213a]">{title}</h3>
      <p className="mx-auto mt-2 max-w-lg text-sm leading-6 text-[#60708b]">{description}</p>
    </div>
  );
}

function buildTimeline(
  detail: ConversationDetailApi | null,
  pending: PendingAssistant | null,
): ChatMessageViewModel[] {
  const messages = detail?.messages ?? [];
  const result: ChatMessageViewModel[] = [];

  for (let index = 0; index < messages.length; index += 1) {
    const message = messages[index];
    let retryQuery: string | null = null;

    if (message.role === "assistant" && message.status === "failed") {
      for (let cursor = index - 1; cursor >= 0; cursor -= 1) {
        if (messages[cursor].role === "user") {
          retryQuery = messages[cursor].content;
          break;
        }
      }
    }

    result.push(mapMessageToViewModel(message, retryQuery));
  }

  if (pending) {
    result.push(mapPendingUserToViewModel(pending));
    result.push(mapPendingAssistantToViewModel(pending));
  }

  return result;
}

function mapPendingUserToViewModel(pending: PendingAssistant): ChatMessageViewModel {
  return {
    uiKey: `${pending.uiKey}-user`,
    role: "user",
    content: pending.userQuery,
    statusLabel: null,
    statusTone: null,
    traceId: null,
    llmModelLabel: null,
    errorMessage: null,
    citations: [],
    feedback: null,
    retry: null,
    streaming: false,
    canGiveFeedback: false,
    createdAtLabel: null,
  };
}

function mapPendingAssistantToViewModel(pending: PendingAssistant): ChatMessageViewModel {
  const stageBanner =
    pending.phase === "streaming" && pending.stage !== null
      ? { label: mapStageToLabel(pending.stage), tone: (pending.stage === "degraded" ? "warning" : "info") as ChatMessageTone }
      : null;
  const resultBanner = pending.phase !== "streaming" ? mapResultTypeToBanner(pending.resultType) : null;
  const banner = stageBanner ?? resultBanner;

  let statusLabel = banner?.label ?? null;
  let statusTone = banner?.tone ?? null;

  if (pending.phase === "cancelled") {
    statusLabel = "已停止生成";
    statusTone = "neutral";
  } else if (pending.phase === "failed") {
    statusLabel = pending.interrupted ? "回答中断" : "回答失败";
    statusTone = pending.interrupted ? "warning" : "danger";
  }

  // Only a passive interruption/failure offers a retry; a user-initiated stop
  // (cancelled) does not, so it never shows the retry prompt block.
  const retry =
    pending.phase === "failed"
      ? { enabled: true, query: pending.userQuery, label: pending.interrupted ? "回答中断，可重试" : "回答失败，可重试" }
      : null;

  return {
    uiKey: pending.messageId ?? `${pending.uiKey}-assistant`,
    role: "assistant",
    content: pending.content,
    statusLabel,
    statusTone,
    traceId: pending.traceId,
    llmModelLabel: null,
    errorMessage: pending.errorMessage,
    citations: pending.citations.map(mapCitationToViewModel),
    feedback: pending.feedback,
    retry,
    streaming: pending.phase === "streaming",
    canGiveFeedback: pending.phase === "completed",
    createdAtLabel: null,
  };
}
