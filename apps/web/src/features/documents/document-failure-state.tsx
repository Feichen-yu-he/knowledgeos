"use client";

import type { DocumentFailureViewModel } from "./view-models";

export type DocumentFailureStateProps = {
  failure: DocumentFailureViewModel;
  onRetry?: () => void;
};

export function DocumentFailureState({ failure, onRetry }: DocumentFailureStateProps) {
  const retryDisabled = !failure.retryEnabled || failure.retryPending || !onRetry;

  return (
    <div className="rounded-lg border border-[#f7c7c2] bg-[#fff7f6] p-4" role="status">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <p className="text-sm font-semibold text-[#912018]">{failure.reasonText}</p>
          {failure.supportingText ? <p className="mt-1 text-xs leading-5 text-[#b5473e]">{failure.supportingText}</p> : null}
        </div>
        <button
          type="button"
          disabled={retryDisabled}
          onClick={onRetry}
          className="shrink-0 rounded-lg border border-[#e9a8a1] bg-white px-3 py-2 text-xs font-semibold text-[#912018] hover:bg-[#fff0ee] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {failure.retryPending ? "正在重试…" : (failure.retryLabel ?? "重试处理")}
        </button>
      </div>
    </div>
  );
}
