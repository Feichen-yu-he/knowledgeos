"use client";

import { useState } from "react";

import type { ChatConversationSummaryViewModel } from "./view-models";

export type ConversationListProps = {
  items: readonly ChatConversationSummaryViewModel[];
  activeConversationId: string | null;
  loading: boolean;
  onCreate: () => void;
  onSelect: (conversationId: string) => void;
  onDelete: (conversationId: string) => void;
};

export function ConversationList({
  items,
  activeConversationId,
  loading,
  onCreate,
  onSelect,
  onDelete,
}: ConversationListProps) {
  const [confirmingId, setConfirmingId] = useState<string | null>(null);

  function handleDeleteClick(conversationId: string) {
    setConfirmingId(conversationId);
  }

  function handleConfirmDelete() {
    if (confirmingId) {
      onDelete(confirmingId);
      setConfirmingId(null);
    }
  }

  function handleCancelDelete() {
    setConfirmingId(null);
  }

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
            const confirming = confirmingId === item.uiKey;

            if (confirming) {
              return (
                <li key={item.uiKey} className="rounded-lg border border-[#f3d6ae] bg-[#fffaf3] px-3 py-2.5">
                  <p className="text-xs font-medium text-[#b54708]">删除后不可恢复</p>
                  <div className="mt-2 flex gap-2">
                    <button
                      type="button"
                      onClick={handleConfirmDelete}
                      className="rounded-md bg-[#b42318] px-3 py-1 text-xs font-semibold text-white transition hover:bg-[#912018]"
                    >
                      确认删除
                    </button>
                    <button
                      type="button"
                      onClick={handleCancelDelete}
                      className="rounded-md border border-[#cbd5e1] px-3 py-1 text-xs font-medium text-[#42526b] transition hover:bg-white"
                    >
                      取消
                    </button>
                  </div>
                </li>
              );
            }

            return (
              <li key={item.uiKey} className="group flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => onSelect(item.uiKey)}
                  aria-current={active ? "true" : undefined}
                  className={`min-w-0 flex-1 rounded-lg px-3 py-2.5 text-left transition ${
                    active ? "bg-[#edf7f6]" : "hover:bg-[#f5f7fa]"
                  }`}
                >
                  <span className={`block truncate text-sm font-medium ${active ? "text-[#075e5b]" : "text-[#16213a]"}`}>
                    {item.titleText}
                  </span>
                  <span className="mt-0.5 block text-xs tabular-nums text-[#8491a6]">{item.updatedAtLabel}</span>
                </button>
                <button
                  type="button"
                  onClick={() => handleDeleteClick(item.uiKey)}
                  aria-label={`删除会话 ${item.titleText}`}
                  className="shrink-0 rounded-md px-2 py-1.5 text-xs text-[#8491a6] transition hover:bg-[#fdecea] hover:text-[#b42318]"
                >
                  删除
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </aside>
  );
}
