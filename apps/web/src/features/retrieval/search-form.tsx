"use client";

import { useId, type FormEvent } from "react";

import type { KnowledgeBaseApiItem } from "@/features/knowledge-base";

import { retrievalQueryMaxLength } from "./mappers";

export type SearchFormProps = {
  query: string;
  knowledgeBases: readonly KnowledgeBaseApiItem[];
  selectedKnowledgeBaseIds: readonly string[];
  isKnowledgeBaseLoading?: boolean;
  isSearching?: boolean;
  queryError?: string;
  onQueryChange: (query: string) => void;
  onKnowledgeBaseSelectionChange: (ids: readonly string[]) => void;
  onSubmit: () => void;
  onClear: () => void;
};

export function SearchForm({
  query,
  knowledgeBases,
  selectedKnowledgeBaseIds,
  isKnowledgeBaseLoading = false,
  isSearching = false,
  queryError,
  onQueryChange,
  onKnowledgeBaseSelectionChange,
  onSubmit,
  onClear,
}: SearchFormProps) {
  const fieldId = useId();
  const selectedIds = new Set(selectedKnowledgeBaseIds);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onSubmit();
  }

  function handleScopeChange(knowledgeBaseId: string, checked: boolean) {
    const nextSelection = new Set(selectedKnowledgeBaseIds);

    if (checked) {
      nextSelection.add(knowledgeBaseId);
    } else {
      nextSelection.delete(knowledgeBaseId);
    }

    onKnowledgeBaseSelectionChange(Array.from(nextSelection));
  }

  return (
    <form className="rounded-xl border border-[#dce3ec] bg-white p-6 shadow-panel" onSubmit={handleSubmit}>
      <div className="border-l-2 border-[#0d8d88] pl-4">
        <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">EVIDENCE RETRIEVAL</p>
        <h2 className="mt-2 text-xl font-semibold text-[#16213a]">检索资料证据</h2>
        <p className="mt-2 max-w-2xl text-sm leading-6 text-[#60708b]">
          输入希望在企业资料中定位的问题。返回内容是原始证据片段，不是模型生成回答。
        </p>
      </div>

      <div className="mt-6">
        <div className="flex items-end justify-between gap-3">
          <label htmlFor={`${fieldId}-query`} className="text-sm font-semibold text-[#16213a]">
            检索问题
          </label>
          <span className="text-xs tabular-nums text-[#8491a6]">{query.length}/{retrievalQueryMaxLength}</span>
        </div>
        <textarea
          id={`${fieldId}-query`}
          rows={4}
          required
          maxLength={retrievalQueryMaxLength}
          value={query}
          disabled={isSearching}
          aria-invalid={Boolean(queryError)}
          aria-describedby={`${fieldId}-query-hint${queryError ? ` ${fieldId}-query-error` : ""}`}
          onChange={(event) => onQueryChange(event.target.value)}
          className="mt-2 w-full resize-y rounded-xl border border-[#cbd5e1] bg-white px-4 py-3 text-sm leading-6 text-[#16213a] outline-none transition placeholder:text-[#94a3b8] focus:border-[#0d8d88] focus:ring-2 focus:ring-[#0d8d88]/10 disabled:bg-[#f5f7fa]"
          placeholder="例如：这份架构方案如何处理租户隔离？"
        />
        <p id={`${fieldId}-query-hint`} className="mt-2 text-xs text-[#8491a6]">
          必填，提交前会移除首尾空格，最多 {retrievalQueryMaxLength} 个字符。
        </p>
        {queryError ? <p id={`${fieldId}-query-error`} className="mt-2 text-xs text-[#b42318]">{queryError}</p> : null}
      </div>

      <fieldset className="mt-6 border-t border-[#e7ecf2] pt-5" disabled={isSearching || isKnowledgeBaseLoading}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <legend className="text-sm font-semibold text-[#16213a]">知识库范围</legend>
            <p className="mt-1 text-xs leading-5 text-[#60708b]">
              不选择表示检索全部已授权知识库；选择后仅缩小本次检索范围。
            </p>
          </div>
          {selectedKnowledgeBaseIds.length > 0 ? (
            <button
              type="button"
              onClick={() => onKnowledgeBaseSelectionChange([])}
              className="text-xs font-medium text-[#08736f] hover:text-[#0d8d88]"
            >
              恢复全部范围
            </button>
          ) : (
            <span className="rounded-full bg-[#edf7f6] px-3 py-1 text-xs font-medium text-[#08736f]">全部已授权范围</span>
          )}
        </div>

        {isKnowledgeBaseLoading ? (
          <p className="mt-4 rounded-lg bg-[#f5f7fa] px-4 py-4 text-sm text-[#60708b]" role="status">正在加载可访问知识库…</p>
        ) : knowledgeBases.length === 0 ? (
          <p className="mt-4 rounded-lg border border-dashed border-[#cbd5e1] px-4 py-5 text-sm text-[#60708b]">
            当前授权范围内没有可检索知识库。
          </p>
        ) : (
          <div className="mt-4 grid gap-2 sm:grid-cols-2">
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

      <div className="mt-6 flex flex-wrap justify-end gap-3 border-t border-[#e7ecf2] pt-5">
        <button
          type="button"
          disabled={isSearching || (!query && selectedKnowledgeBaseIds.length === 0)}
          onClick={onClear}
          className="rounded-lg border border-[#cbd5e1] px-4 py-2.5 text-sm font-medium text-[#42526b] hover:bg-[#f5f7fa] disabled:cursor-not-allowed disabled:opacity-50"
        >
          清空
        </button>
        <button
          type="submit"
          disabled={isSearching || isKnowledgeBaseLoading || knowledgeBases.length === 0}
          className="rounded-lg bg-[#0d8d88] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#08736f] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isSearching ? "正在检索证据…" : "检索证据"}
        </button>
      </div>
    </form>
  );
}
