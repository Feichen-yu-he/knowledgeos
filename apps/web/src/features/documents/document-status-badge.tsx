import type { DocumentStatusTone, DocumentStatusViewModel } from "./view-models";

export type DocumentStatusBadgeProps = {
  status: DocumentStatusViewModel;
};

const toneClassNames: Record<DocumentStatusTone, string> = {
  neutral: "bg-[#eef2f7] text-[#42526b]",
  info: "bg-[#e9f3ff] text-[#175cd3]",
  success: "bg-[#eaf8f1] text-[#067647]",
  warning: "bg-[#fff4e5] text-[#b54708]",
  danger: "bg-[#fff0ee] text-[#b42318]",
};

export function DocumentStatusBadge({ status }: DocumentStatusBadgeProps) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2.5 py-1 text-xs font-semibold ${toneClassNames[status.tone]}`}
      title={status.assistiveText}
    >
      {status.statusLabel}
      {status.assistiveText ? <span className="sr-only">：{status.assistiveText}</span> : null}
    </span>
  );
}
