"use client";

import { useId, useState } from "react";

import type { FeedbackApi, FeedbackRatingApi } from "./api-types";

export type FeedbackFormProps = {
  current: FeedbackApi | null;
  onSubmit: (draft: { rating: FeedbackRatingApi; reason: string }) => Promise<void>;
};

/**
 * Helpful / not-helpful toggle with an optional free-text reason. The server
 * upserts one feedback row per user per message, so re-selecting and
 * resubmitting overwrites the previous value.
 *
 * The component derives its initial state from `current`; callers should give
 * it a stable key tied to `current.id` so a new feedback row remounts it.
 */
export function FeedbackForm({ current, onSubmit }: FeedbackFormProps) {
  const [rating, setRating] = useState<FeedbackRatingApi | null>(current?.rating ?? null);
  const [reason, setReason] = useState(current?.reason ?? "");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reasonId = useId();

  async function handleSubmit() {
    if (!rating || pending) {
      return;
    }

    setPending(true);
    setError(null);

    try {
      await onSubmit({ rating, reason: rating === "not_helpful" ? reason.trim() : "" });
    } catch {
      setError("反馈提交失败，请稍后重试。");
    } finally {
      setPending(false);
    }
  }

  const toggleClass = (selected: boolean) =>
    `rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
      selected
        ? "border-[#79bbb7] bg-[#edf7f6] text-[#08736f]"
        : "border-[#dce3ec] bg-white text-[#42526b] hover:bg-[#f5f7fa]"
    }`;

  return (
    <div className="mt-4 border-t border-[#edf0f4] pt-3" aria-label="回答反馈">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-[#8491a6]">这条回答对你有帮助吗？</span>
        <button
          type="button"
          aria-pressed={rating === "helpful"}
          onClick={() => setRating("helpful")}
          className={toggleClass(rating === "helpful")}
        >
          有帮助
        </button>
        <button
          type="button"
          aria-pressed={rating === "not_helpful"}
          onClick={() => setRating("not_helpful")}
          className={toggleClass(rating === "not_helpful")}
        >
          无帮助
        </button>
        {rating ? (
          <button
            type="button"
            onClick={() => void handleSubmit()}
            disabled={pending}
            className="rounded-lg bg-[#0d8d88] px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-[#08736f] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {pending ? "提交中…" : "提交反馈"}
          </button>
        ) : null}
      </div>

      {rating === "not_helpful" ? (
        <div className="mt-3">
          <label htmlFor={reasonId} className="mb-1.5 block text-xs font-medium text-[#60708b]">
            原因（可选）
          </label>
          <textarea
            id={reasonId}
            value={reason}
            maxLength={2000}
            rows={2}
            onChange={(event) => setReason(event.target.value)}
            placeholder="例如：回答没有引用到相关章节。"
            className="w-full resize-y rounded-lg border border-[#cbd5e1] bg-white px-3 py-2 text-sm leading-6 text-[#16213a] outline-none transition placeholder:text-[#94a3b8] focus:border-[#0d8d88] focus:ring-2 focus:ring-[#0d8d88]/10"
          />
        </div>
      ) : null}

      {error ? <p className="mt-2 text-xs text-[#b42318]" role="alert">{error}</p> : null}
      {current ? (
        <p className="mt-2 text-xs text-[#8491a6]">
          已提交反馈：{current.rating === "helpful" ? "有帮助" : "无帮助"}，可重新选择后覆盖。
        </p>
      ) : null}
    </div>
  );
}
