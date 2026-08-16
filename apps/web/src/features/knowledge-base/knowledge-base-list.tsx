"use client";

import type { KnowledgeBaseListItemViewModel } from "./view-models";

export type KnowledgeBaseListProps = {
  items: readonly KnowledgeBaseListItemViewModel[];
  selectedItemKey?: string;
  emptyTitle?: string;
  emptyDescription?: string;
  onSelect?: (itemKey: string) => void;
};

type CardContentProps = {
  item: KnowledgeBaseListItemViewModel;
  selected: boolean;
};

function CardContent({ item, selected }: CardContentProps) {
  return (
    <>
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h3 className="truncate text-base font-semibold text-[#16213a]">{item.titleText}</h3>
          <p className="mt-2 line-clamp-2 text-sm leading-6 text-[#60708b]">{item.summaryText}</p>
        </div>
        <span
          className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-medium ${
            selected ? "bg-[#0d8d88] text-white" : "bg-[#edf7f6] text-[#08736f]"
          }`}
        >
          {item.accessLabel}
        </span>
      </div>

      <dl className="mt-5 grid grid-cols-2 gap-3 border-t border-[#e7ecf2] pt-4 text-xs text-[#60708b]">
        <div>
          <dt className="sr-only">文档数量</dt>
          <dd>{item.documentCountLabel}</dd>
        </div>
        <div>
          <dt className="sr-only">成员数量</dt>
          <dd>{item.memberCountLabel}</dd>
        </div>
        <div className="col-span-2">
          <dt className="sr-only">更新时间</dt>
          <dd>{item.updatedTimeLabel}</dd>
        </div>
      </dl>
    </>
  );
}

export function KnowledgeBaseList({
  items,
  selectedItemKey,
  emptyTitle = "还没有知识库",
  emptyDescription = "创建知识库后，可在这里查看资料和成员概况。",
  onSelect,
}: KnowledgeBaseListProps) {
  if (items.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-[#cbd5e1] bg-white px-6 py-12 text-center">
        <h3 className="text-base font-semibold text-[#16213a]">{emptyTitle}</h3>
        <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-[#60708b]">{emptyDescription}</p>
      </div>
    );
  }

  return (
    <ul className="grid gap-4 md:grid-cols-2" aria-label="知识库列表">
      {items.map((item) => {
        const selected = item.uiKey === selectedItemKey;
        const className = `block w-full rounded-xl border bg-white p-5 text-left shadow-panel transition ${
          selected ? "border-[#0d8d88] ring-2 ring-[#0d8d88]/10" : "border-[#dce3ec]"
        } ${onSelect ? "hover:-translate-y-0.5 hover:border-[#9accca]" : ""}`;

        return (
          <li key={item.uiKey}>
            {onSelect ? (
              <button type="button" className={className} onClick={() => onSelect(item.uiKey)} aria-pressed={selected}>
                <CardContent item={item} selected={selected} />
              </button>
            ) : (
              <article className={className}>
                <CardContent item={item} selected={selected} />
              </article>
            )}
          </li>
        );
      })}
    </ul>
  );
}
