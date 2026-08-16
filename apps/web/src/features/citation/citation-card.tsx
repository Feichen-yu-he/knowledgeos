"use client";

import { useState } from "react";

import type { CitationViewModel } from "./view-models";

export type CitationCardProps = {
  citation: CitationViewModel;
};

/**
 * Source card for one citation. Collapsed by default; expanding reveals the
 * chunk snapshot frozen at answer time. Only display metadata is rendered —
 * internal document/chunk/tenant ids never reach this component.
 */
export function CitationCard({ citation }: CitationCardProps) {
  const [expanded, setExpanded] = useState(false);

  return (
    <article
      id={`citation-${citation.evidenceId}`}
      tabIndex={-1}
      aria-label={`来源 ${citation.evidenceId}`}
      className="scroll-mt-4 overflow-hidden rounded-xl border border-[#dce3ec] bg-white shadow-panel outline-none focus-visible:ring-2 focus-visible:ring-[#0d8d88]/30"
    >
      <div className="flex items-start gap-3 px-4 py-3">
        <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-[#101a30] text-[11px] font-semibold tabular-nums text-white" aria-hidden="true">
          {citation.evidenceId}
        </span>
        <div className="min-w-0 flex-1">
          <h4 className="truncate text-sm font-semibold text-[#16213a]">{citation.sourceLabel}</h4>
          <p className="mt-1 truncate text-xs text-[#60708b]">
            {citation.versionLabel} · {citation.locationLabel}
          </p>
        </div>
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          aria-expanded={expanded}
          className="shrink-0 rounded-lg border border-[#cbd5e1] px-3 py-1.5 text-xs font-medium text-[#42526b] transition hover:bg-[#f5f7fa]"
        >
          {expanded ? "收起原文" : "查看原文"}
        </button>
      </div>
      {expanded ? (
        <blockquote className="border-t border-[#edf0f4] bg-[#fafbfc] px-4 py-3 text-[13px] leading-6 text-[#42526b]">
          <span className="mb-1 block text-[10px] font-semibold tracking-[0.1em] text-[#8491a6]">原文快照</span>
          <p className="whitespace-pre-wrap">{citation.snapshotText}</p>
        </blockquote>
      ) : null}
    </article>
  );
}
