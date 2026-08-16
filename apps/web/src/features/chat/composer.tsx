"use client";

import { useId, type FormEvent } from "react";

import type { KnowledgeBaseApiItem } from "@/features/knowledge-base";

import { chatQueryMaxLength } from "./mappers";

export type ScopeSelectorProps = {
  knowledgeBases: readonly KnowledgeBaseApiItem[];
  selectedKnowledgeBaseIds: readonly string[];
  disabled: boolean;
  onChange: (ids: readonly string[]) => void;
};

export function ScopeSelector({ knowledgeBases, selectedKnowledgeBaseIds, disabled, onChange }: ScopeSelectorProps) {
  const selectedIds = new Set(selectedKnowledgeBaseIds);

  function handleScopeChange(knowledgeBaseId: string, checked: boolean) {
    const next = new Set(selectedKnowledgeBaseIds);
    if (checked) {
      next.add(knowledgeBaseId);
    } else {
      next.delete(knowledgeBaseId);
    }
    onChange(Array.from(next));
  }

  return (
    <fieldset className="border-t border-[#e7ecf2] pt-4" disabled={disabled}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <legend className="text-sm font-semibold text-[#16213a]">本次提问的知识库范围</legend>
          <p className="mt-1 text-xs leading-5 text-[#60708b]">
            不选择表示使用会话的完整已授权范围；选择后仅缩小本次提问范围。
          </p>
        </div>
        {selectedKnowledgeBaseIds.length > 0 ? (
          <button
            type="button"
            onClick={() => onChange([])}
            className="text-xs font-medium text-[#08736f] hover:text-[#0d8d88]"
          >
            恢复全部范围
          </button>
        ) : (
          <span className="rounded-full bg-[#edf7f6] px-3 py-1 text-xs font-medium text-[#08736f]">全部已授权范围</span>
        )}
      </div>

      {knowledgeBases.length === 0 ? (
        <p className="mt-3 rounded-lg border border-dashed border-[#cbd5e1] px-4 py-4 text-sm text-[#60708b]">
          当前授权范围内没有可问答知识库。
        </p>
      ) : (
        <div className="mt-3 grid gap-2 sm:grid-cols-2">
          {knowledgeBases.map((knowledgeBase) => (
            <label
              key={knowledgeBase.id}
              className={`flex cursor-pointer items-start gap-3 rounded-lg border px-4 py-3 transition ${
                selectedIds.has(knowledgeBase.id)
                  ? "border-[#79bbb7] bg-[#edf7f6]"
                  : "border-[#dce3ec] bg-white hover:border-[#9accca]"
              }`}
            >
              <input
                type="checkbox"
                checked={selectedIds.has(knowledgeBase.id)}
                onChange={(event) => handleScopeChange(knowledgeBase.id, event.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-[#94a3b8] text-[#0d8d88] focus:ring-[#0d8d88]"
              />
              <span className="min-w-0">
                <span className="block truncate text-sm font-medium text-[#16213a]">{knowledgeBase.name}</span>
                <span className="mt-0.5 block text-xs text-[#60708b]">{knowledgeBase.document_count} 份文档</span>
              </span>
            </label>
          ))}
        </div>
      )}
    </fieldset>
  );
}

export type ComposerProps = {
  query: string;
  queryError: string | null;
  knowledgeBases: readonly KnowledgeBaseApiItem[];
  selectedKnowledgeBaseIds: readonly string[];
  isKnowledgeBaseLoading: boolean;
  hasAuthorizedKnowledgeBases: boolean;
  isStreaming: boolean;
  isDisabled: boolean;
  onQueryChange: (query: string) => void;
  onScopeChange: (ids: readonly string[]) => void;
  onSubmit: () => void;
  onCancel: () => void;
};

export function Composer({
  query,
  queryError,
  knowledgeBases,
  selectedKnowledgeBaseIds,
  isKnowledgeBaseLoading,
  hasAuthorizedKnowledgeBases,
  isStreaming,
  isDisabled,
  onQueryChange,
  onScopeChange,
  onSubmit,
  onCancel,
}: ComposerProps) {
  const fieldId = useId();

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isStreaming && !isDisabled) {
      onSubmit();
    }
  }

  const submitDisabled = isDisabled || !hasAuthorizedKnowledgeBases || query.trim().length === 0;

  return (
    <form className="rounded-xl border border-[#dce3ec] bg-white p-6 shadow-panel" onSubmit={handleSubmit}>
      <div className="border-l-2 border-[#0d8d88] pl-4">
        <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">KNOWLEDGE ASSISTANT</p>
        <h2 className="mt-2 text-xl font-semibold text-[#16213a]">向企业资料提问</h2>
        <p className="mt-2 max-w-2xl text-sm leading-6 text-[#60708b]">
          回答仅在服务端已授权范围内生成，每个关键结论都会引用对应来源。
        </p>
      </div>

      <div className="mt-6">
        <div className="flex items-end justify-between gap-3">
          <label htmlFor={`${fieldId}-query`} className="text-sm font-semibold text-[#16213a]">
            问题
          </label>
          <span className="text-xs tabular-nums text-[#8491a6]">{query.length}/{chatQueryMaxLength}</span>
        </div>
        <textarea
          id={`${fieldId}-query`}
          rows={4}
          required
          maxLength={chatQueryMaxLength}
          value={query}
          disabled={isStreaming}
          aria-invalid={Boolean(queryError)}
          aria-describedby={`${fieldId}-query-hint${queryError ? ` ${fieldId}-query-error` : ""}`}
          onChange={(event) => onQueryChange(event.target.value)}
          className="mt-2 w-full resize-y rounded-xl border border-[#cbd5e1] bg-white px-4 py-3 text-sm leading-6 text-[#16213a] outline-none transition placeholder:text-[#94a3b8] focus:border-[#0d8d88] focus:ring-2 focus:ring-[#0d8d88]/10 disabled:bg-[#f5f7fa]"
          placeholder="例如：这份架构方案如何处理租户隔离？"
        />
        <p id={`${fieldId}-query-hint`} className="mt-2 text-xs text-[#8491a6]">
          必填，提交前会移除首尾空格，最多 {chatQueryMaxLength} 个字符。
        </p>
        {queryError ? <p id={`${fieldId}-query-error`} className="mt-2 text-xs text-[#b42318]">{queryError}</p> : null}
      </div>

      {isKnowledgeBaseLoading ? (
        <p className="mt-5 rounded-lg bg-[#f5f7fa] px-4 py-4 text-sm text-[#60708b]" role="status">
          正在加载可访问知识库…
        </p>
      ) : (
        <div className="mt-5">
          <ScopeSelector
            knowledgeBases={knowledgeBases}
            selectedKnowledgeBaseIds={selectedKnowledgeBaseIds}
            disabled={isStreaming}
            onChange={onScopeChange}
          />
        </div>
      )}

      <div className="mt-6 flex flex-wrap justify-end gap-3 border-t border-[#e7ecf2] pt-5">
        {isStreaming ? (
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg border border-[#cbd5e1] px-5 py-2.5 text-sm font-medium text-[#42526b] transition hover:bg-[#f5f7fa]"
          >
            停止生成
          </button>
        ) : (
          <button
            type="submit"
            disabled={submitDisabled}
            className="rounded-lg bg-[#0d8d88] px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-[#08736f] disabled:cursor-not-allowed disabled:opacity-50"
          >
            发送问题
          </button>
        )}
      </div>
    </form>
  );
}
