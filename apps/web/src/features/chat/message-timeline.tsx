"use client";

import type { FeedbackRatingApi } from "@/features/feedback/api-types";

import { AssistantMessage } from "./assistant-message";
import { UserMessage } from "./user-message";
import type { ChatMessageViewModel } from "./view-models";

export type MessageTimelineProps = {
  messages: readonly ChatMessageViewModel[];
  onSubmitFeedback: (messageId: string, draft: { rating: FeedbackRatingApi; reason: string }) => Promise<void>;
  onRetry: (query: string) => void;
};

export function MessageTimeline({ messages, onSubmitFeedback, onRetry }: MessageTimelineProps) {
  if (messages.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-[#cbd5e1] bg-white px-6 py-12 text-center" role="status">
        <span className="mx-auto grid h-10 w-10 place-items-center rounded-full bg-[#edf7f6] text-lg text-[#08736f]" aria-hidden="true">
          ?
        </span>
        <h3 className="mt-4 text-base font-semibold text-[#16213a]">开始你的第一次问答</h3>
        <p className="mx-auto mt-2 max-w-lg text-sm leading-6 text-[#60708b]">
          在下方输入问题，回答会流式显示，并附上服务端校验过的来源卡片。
        </p>
      </div>
    );
  }

  return (
    <ol className="space-y-5" aria-label="消息时间线">
      {messages.map((message) =>
        message.role === "user" ? (
          <UserMessage key={message.uiKey} message={message} />
        ) : (
          <AssistantMessage
            key={message.uiKey}
            message={message}
            onSubmitFeedback={onSubmitFeedback}
            onRetry={onRetry}
          />
        ),
      )}
    </ol>
  );
}
