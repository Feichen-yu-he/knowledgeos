"use client";

import { AnswerText, CitationCard } from "@/features/citation";
import { FeedbackForm } from "@/features/feedback";
import type { FeedbackRatingApi } from "@/features/feedback/api-types";

import type { ChatMessageTone, ChatMessageViewModel } from "./view-models";

const toneClasses: Record<ChatMessageTone, string> = {
  neutral: "bg-[#f1f5f9] text-[#475569]",
  info: "bg-[#edf7f6] text-[#08736f]",
  success: "bg-[#e8f5e9] text-[#2e7d32]",
  warning: "bg-[#fff0dc] text-[#b54708]",
  danger: "bg-[#fdecea] text-[#b42318]",
};

export type AssistantMessageProps = {
  message: ChatMessageViewModel;
  onSubmitFeedback: (messageId: string, draft: { rating: FeedbackRatingApi; reason: string }) => Promise<void>;
  onRetry: (query: string) => void;
};

export function AssistantMessage({ message, onSubmitFeedback, onRetry }: AssistantMessageProps) {
  const retry = message.retry;
  const showPendingHint = message.streaming && message.content.length === 0;

  return (
    <li className="flex justify-start">
      <article className="w-full max-w-[92%] rounded-2xl rounded-bl-md border border-[#dce3ec] bg-white px-5 py-4 shadow-panel sm:max-w-[82%]">
        <header className="flex flex-wrap items-center gap-2">
          <span className="grid h-7 w-7 place-items-center rounded-lg bg-[#101a30] text-xs font-bold text-white" aria-hidden="true">
            K
          </span>
          <span className="text-sm font-semibold text-[#16213a]">知识助手</span>
          {message.statusLabel ? (
            <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${toneClasses[message.statusTone ?? "neutral"]}`}>
              {message.statusLabel}
            </span>
          ) : null}
          {message.createdAtLabel ? (
            <span className="ml-auto text-xs tabular-nums text-[#8491a6]">{message.createdAtLabel}</span>
          ) : null}
        </header>

        <div className="mt-3">
          {showPendingHint ? (
            <div className="flex items-center gap-3 py-1" role="status">
              <span className="h-4 w-4 animate-spin rounded-full border-2 border-[#cfe7e5] border-t-[#0d8d88]" aria-hidden="true" />
              <span className="text-sm text-[#60708b]">{message.statusLabel ?? "正在生成回答…"}</span>
            </div>
          ) : (
            <AnswerText content={message.content} citations={message.citations} />
          )}
        </div>

        {message.errorMessage ? (
          <p className="mt-3 rounded-lg bg-[#fdecea] px-4 py-3 text-xs leading-5 text-[#b42318]" role="alert">
            {message.errorMessage}
          </p>
        ) : null}

        {retry ? (
          <div className="mt-3 flex flex-wrap items-center gap-3 rounded-lg bg-[#fffaf3] px-4 py-3">
            <span className="text-xs leading-5 text-[#b54708]">回答未完成，可保留已生成内容并重试。</span>
            <button
              type="button"
              onClick={() => onRetry(retry.query)}
              className="rounded-lg bg-[#0d8d88] px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-[#08736f]"
            >
              重试
            </button>
          </div>
        ) : null}

        {message.citations.length > 0 ? (
          <section className="mt-4 border-t border-[#edf0f4] pt-4" aria-labelledby={`${message.uiKey}-citations-title`}>
            <h4 id={`${message.uiKey}-citations-title`} className="mb-3 text-sm font-semibold text-[#16213a]">
              来源（{message.citations.length}）
            </h4>
            <ol className="space-y-2">
              {message.citations.map((citation) => (
                <li key={citation.uiKey}>
                  <CitationCard citation={citation} />
                </li>
              ))}
            </ol>
          </section>
        ) : null}

        {message.canGiveFeedback ? (
          <FeedbackForm
            key={message.feedback?.id ?? "none"}
            current={message.feedback}
            onSubmit={(draft) => onSubmitFeedback(message.uiKey, draft)}
          />
        ) : null}

        {message.traceId ? (
          <p className="mt-3 text-[10px] tabular-nums text-[#94a3b8]">本次回答编号 {message.traceId}</p>
        ) : null}
      </article>
    </li>
  );
}
