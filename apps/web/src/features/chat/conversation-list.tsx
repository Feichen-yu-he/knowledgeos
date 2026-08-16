"use client";

import type { ChatConversationSummaryViewModel } from "./view-models";

export type ConversationListProps = {
  items: readonly ChatConversationSummaryViewModel[];
  activeConversationId: string | null;
  loading: boolean;
  onCreate: () => void;
  onSelect: (conversationId: string) => void;
};

export function ConversationList({
  items,
  activeConversationId,
  loading,
  onCreate,
  onSelect,
}: ConversationListProps) {
  return (
    <aside className="flex min-h-0 flex-col rounded-xl border border-[#dce3ec] bg-white shadow-panel" aria-label="会话列表">
      <div className="flex items-center justify-between gap-2 border-b border-[#e7ecf2] px-4 py-3">
        <h2 className="text-sm font-semibold text-[#16213a]">会话</h2>
        <button
          type="button"
          onClick={onCreate}
          className="rounded-lg bg-[#0d8d88] px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-[#08736f]"
        >
          新建会话
        </button>
      </div>

      {loading ? (
        <p className="px-4 py-5 text-sm text-[#60708b]" role="status">正在加载会话…</p>
      ) : items.length === 0 ? (
        <p className="px-4 py-5 text-sm leading-6 text-[#8491a6]">
          还没有会话。输入问题后会自动创建首个会话。
        </p>
      ) : (
        <ul className="min-h-0 flex-1 overflow-y-auto p-2">
          {items.map((item) => {
            const active = item.uiKey === activeConversationId;
            return (
              <li key={item.uiKey}>
                <button
                  type="button"
                  onClick={() => onSelect(item.uiKey)}
                  aria-current={active ? "true" : undefined}
                  className={`w-full rounded-lg px-3 py-2.5 text-left transition ${
                    active ? "bg-[#edf7f6]" : "hover:bg-[#f5f7fa]"
                  }`}
                >
                  <span className={`block truncate text-sm font-medium ${active ? "text-[#075e5b]" : "text-[#16213a]"}`}>
                    {item.titleText}
                  </span>
                  <span className="mt-0.5 block text-xs tabular-nums text-[#8491a6]">{item.updatedAtLabel}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </aside>
  );
}
