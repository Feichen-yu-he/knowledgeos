"use client";

import { useEffect, useMemo, useState } from "react";

import { useAuth } from "@/features/auth";
import { knowledgeBaseApi, type KnowledgeBaseApiItem } from "@/features/knowledge-base";
import { ApiError } from "@/lib/api/client";

import { retrievalApi } from "./api";
import type { RetrievalSearchResultApi } from "./api-types";
import { EvidenceResultList } from "./evidence-result-list";
import { buildRetrievalSearchRequest, mapRetrievalResultToViewModel, retrievalQueryMaxLength } from "./mappers";
import { SearchForm } from "./search-form";

type KnowledgeBaseLoadState = "loading" | "ready" | "error";
type SearchState = "idle" | "searching" | "results" | "empty" | "error";

function isApiStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

function getSearchErrorMessage(error: unknown): string {
  if (isApiStatus(error, 422)) {
    return "问题内容不符合检索要求，请修改后重试。";
  }

  if (isApiStatus(error, 503)) {
    return "检索服务暂时不可用，请稍后重试。";
  }

  if (error instanceof TypeError) {
    return "暂时无法连接检索服务，请检查网络后重试。";
  }

  return "本次检索未完成，请稍后重试。";
}

type StatePanelProps = {
  title: string;
  description: string;
  tone?: "neutral" | "warning";
};

function StatePanel({ title, description, tone = "neutral" }: StatePanelProps) {
  const classNames = tone === "warning"
    ? "border-[#f3d6ae] bg-[#fffaf3]"
    : "border-[#dce3ec] bg-white";

  return (
    <div className={`rounded-xl border border-dashed px-6 py-12 text-center ${classNames}`} role={tone === "warning" ? "alert" : "status"}>
      <span className={`mx-auto grid h-10 w-10 place-items-center rounded-full text-sm font-semibold ${
        tone === "warning" ? "bg-[#fff0dc] text-[#b54708]" : "bg-[#edf7f6] text-[#08736f]"
      }`} aria-hidden="true">
        {tone === "warning" ? "!" : "⌕"}
      </span>
      <h3 className="mt-4 text-base font-semibold text-[#16213a]">{title}</h3>
      <p className="mx-auto mt-2 max-w-lg text-sm leading-6 text-[#60708b]">{description}</p>
    </div>
  );
}

export function RetrievalWorkspace() {
  const { refreshSession } = useAuth();
  const [query, setQuery] = useState("");
  const [queryError, setQueryError] = useState<string | undefined>();
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseApiItem[]>([]);
  const [knowledgeBaseState, setKnowledgeBaseState] = useState<KnowledgeBaseLoadState>("loading");
  const [selectedKnowledgeBaseIds, setSelectedKnowledgeBaseIds] = useState<readonly string[]>([]);
  const [searchState, setSearchState] = useState<SearchState>("idle");
  const [results, setResults] = useState<RetrievalSearchResultApi[]>([]);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [traceId, setTraceId] = useState<string | null>(null);

  useEffect(() => {
    let active = true;

    void knowledgeBaseApi
      .list()
      .then((response) => {
        if (active) {
          setKnowledgeBases(response.items);
          setKnowledgeBaseState("ready");
        }
      })
      .catch((error: unknown) => {
        if (!active) {
          return;
        }

        if (isApiStatus(error, 401)) {
          void refreshSession();
          return;
        }

        setKnowledgeBaseState("error");
      });

    return () => {
      active = false;
    };
  }, [refreshSession]);

  const knowledgeBaseNames = useMemo(
    () => new Map(knowledgeBases.map((knowledgeBase) => [knowledgeBase.id, knowledgeBase.name])),
    [knowledgeBases],
  );
  const resultViewModels = useMemo(
    () => results.map((result) => mapRetrievalResultToViewModel(result, knowledgeBaseNames)),
    [knowledgeBaseNames, results],
  );

  async function handleSearch() {
    const normalizedQuery = query.trim();

    if (!normalizedQuery) {
      setQueryError("请输入需要检索的问题。");
      return;
    }

    if (normalizedQuery.length > retrievalQueryMaxLength) {
      setQueryError(`问题不能超过 ${retrievalQueryMaxLength} 个字符。`);
      return;
    }

    setQueryError(undefined);
    setSearchError(null);
    setTraceId(null);
    setResults([]);
    setSearchState("searching");

    try {
      const response = await retrievalApi.search(
        buildRetrievalSearchRequest(normalizedQuery, selectedKnowledgeBaseIds),
      );
      setTraceId(response.trace_id);
      setResults(response.results);
      setSearchState(response.results.length > 0 ? "results" : "empty");
    } catch (error) {
      if (isApiStatus(error, 401)) {
        await refreshSession();
        return;
      }

      setSearchError(getSearchErrorMessage(error));
      setSearchState("error");
    }
  }

  function handleClear() {
    setQuery("");
    setQueryError(undefined);
    setSelectedKnowledgeBaseIds([]);
    setResults([]);
    setSearchError(null);
    setTraceId(null);
    setSearchState("idle");
  }

  function resetSearchOutput() {
    setResults([]);
    setSearchError(null);
    setTraceId(null);
    setSearchState("idle");
  }

  function renderSearchOutput() {
    if (knowledgeBaseState === "error") {
      return (
        <StatePanel
          title="知识库范围加载失败"
          description="暂时无法读取当前账号的授权知识库，请稍后重新进入工作台。"
          tone="warning"
        />
      );
    }

    if (knowledgeBaseState === "ready" && knowledgeBases.length === 0) {
      return (
        <StatePanel
          title="暂无可检索知识库"
          description="当前授权范围内没有可检索资料。获得知识库访问权限后，可从这里检索证据。"
        />
      );
    }

    if (searchState === "searching") {
      return (
        <div className="rounded-xl border border-[#dce3ec] bg-white px-6 py-12 text-center" role="status">
          <span className="mx-auto block h-9 w-9 animate-spin rounded-full border-[3px] border-[#cfe7e5] border-t-[#0d8d88]" aria-hidden="true" />
          <p className="mt-4 text-sm font-medium text-[#42526b]">正在定位授权范围内的证据片段…</p>
        </div>
      );
    }

    if (searchState === "error") {
      return <StatePanel title="检索未完成" description={searchError ?? "请稍后重试。"} tone="warning" />;
    }

    if (searchState === "empty") {
      return (
        <StatePanel
          title="没有找到相关证据"
          description="后端已安全完成检索，但当前范围内没有返回匹配片段。可以调整问题表达或知识库范围后重试。"
        />
      );
    }

    if (searchState === "results") {
      return <EvidenceResultList results={resultViewModels} />;
    }

    return (
      <StatePanel
        title="等待检索"
        description="输入问题并选择范围后开始检索。结果将以原始 Evidence Chunk 展示，不会生成总结或回答。"
      />
    );
  }

  return (
    <div className="space-y-6">
      <SearchForm
        query={query}
        knowledgeBases={knowledgeBases}
        selectedKnowledgeBaseIds={selectedKnowledgeBaseIds}
        isKnowledgeBaseLoading={knowledgeBaseState === "loading"}
        isSearching={searchState === "searching"}
        queryError={queryError}
        onQueryChange={(value) => {
          setQuery(value);
          setQueryError(undefined);
          resetSearchOutput();
        }}
        onKnowledgeBaseSelectionChange={(ids) => {
          setSelectedKnowledgeBaseIds(ids);
          resetSearchOutput();
        }}
        onSubmit={() => void handleSearch()}
        onClear={handleClear}
      />

      <section aria-labelledby="retrieval-results-title">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3 border-l-2 border-[#0d8d88] pl-4">
          <div>
            <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">EVIDENCE CHUNKS</p>
            <h2 id="retrieval-results-title" className="mt-2 text-xl font-semibold text-[#16213a]">检索证据</h2>
            <p className="mt-1 text-sm text-[#60708b]">结果保持原始上下文，相关度仅表示检索排序分数。</p>
          </div>
          {searchState === "results" || searchState === "empty" ? (
            <div className="text-right">
              <p className="text-sm font-semibold tabular-nums text-[#16213a]">{results.length} 条结果</p>
              {traceId ? <p className="mt-1 text-[10px] text-[#94a3b8]">本次检索编号 {traceId}</p> : null}
            </div>
          ) : null}
        </div>
        {renderSearchOutput()}
      </section>
    </div>
  );
}
