import type { EvidenceResultViewModel } from "./view-models";

export type EvidenceResultListProps = {
  results: readonly EvidenceResultViewModel[];
};

export function EvidenceResultList({ results }: EvidenceResultListProps) {
  return (
    <ol className="space-y-4" aria-label="检索证据列表">
      {results.map((result, index) => (
        <li key={result.uiKey} className="overflow-hidden rounded-xl border border-[#dce3ec] bg-white shadow-panel">
          <article aria-labelledby={`${result.uiKey}-title`}>
            <header className="flex flex-col gap-4 border-b border-[#e7ecf2] px-5 py-4 sm:flex-row sm:items-start sm:justify-between">
              <div className="flex min-w-0 items-start gap-3">
                <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-[#101a30] text-xs font-semibold tabular-nums text-white" aria-hidden="true">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <div className="min-w-0">
                  <h3 id={`${result.uiKey}-title`} className="truncate text-sm font-semibold text-[#16213a]">{result.titleText}</h3>
                  <p className="mt-1 truncate text-xs text-[#60708b]">{result.knowledgeBaseLabel} · {result.sectionPathLabel}</p>
                </div>
              </div>
              <div className="shrink-0 rounded-lg bg-[#edf7f6] px-3 py-2 text-right">
                <span className="block text-[10px] font-semibold tracking-[0.08em] text-[#08736f]">相关度</span>
                <span className="mt-0.5 block text-sm font-semibold tabular-nums text-[#075e5b]">{result.relevanceLabel}</span>
              </div>
            </header>

            <div className="px-5 py-5">
              <p className="whitespace-pre-wrap text-sm leading-7 text-[#34435c]">{result.contentText}</p>
              <dl className="mt-5 flex flex-wrap gap-x-5 gap-y-2 border-t border-[#edf0f4] pt-4 text-xs text-[#60708b]">
                <div className="flex gap-1.5"><dt className="text-[#8491a6]">位置</dt><dd>{result.pageLabel}</dd></div>
                <div className="flex gap-1.5"><dt className="text-[#8491a6]">版本</dt><dd>{result.versionLabel}</dd></div>
                <div className="flex gap-1.5"><dt className="text-[#8491a6]">格式</dt><dd>{result.mimeTypeLabel}</dd></div>
                <div className="flex gap-1.5"><dt className="text-[#8491a6]">技术信息</dt><dd>{result.technicalLabel}</dd></div>
              </dl>
            </div>
          </article>
        </li>
      ))}
    </ol>
  );
}
