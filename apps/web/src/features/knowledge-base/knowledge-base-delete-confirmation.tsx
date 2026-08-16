"use client";

export type KnowledgeBaseDeleteConfirmationProps = {
  knowledgeBaseName: string;
  isDeleting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
};

export function KnowledgeBaseDeleteConfirmation({
  knowledgeBaseName,
  isDeleting,
  onCancel,
  onConfirm,
}: KnowledgeBaseDeleteConfirmationProps) {
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-[#101a30]/45 px-5" role="presentation">
      <section
        aria-describedby="knowledge-base-delete-description"
        aria-labelledby="knowledge-base-delete-title"
        aria-modal="true"
        className="w-full max-w-md rounded-xl border border-[#f0c9c4] bg-white p-6 shadow-xl"
        role="dialog"
      >
        <p className="text-xs font-semibold tracking-[0.12em] text-[#b42318]">DELETE KNOWLEDGE BASE</p>
        <h2 id="knowledge-base-delete-title" className="mt-2 text-lg font-semibold text-[#16213a]">
          删除知识库“{knowledgeBaseName}”吗？
        </h2>
        <p id="knowledge-base-delete-description" className="mt-3 text-sm leading-6 text-[#60708b]">
          删除后该知识库将不再出现在列表与检索范围中。此操作只对空知识库可用，且不可撤销。
        </p>
        <div className="mt-6 flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
          <button
            type="button"
            disabled={isDeleting}
            onClick={onCancel}
            className="rounded-lg border border-[#cbd5e1] px-4 py-2.5 text-sm font-semibold text-[#42526b] hover:border-[#0d8d88] hover:text-[#08736f] disabled:cursor-not-allowed disabled:opacity-50"
          >
            取消
          </button>
          <button
            type="button"
            disabled={isDeleting}
            onClick={onConfirm}
            className="rounded-lg bg-[#b42318] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#912018] disabled:cursor-not-allowed disabled:opacity-60"
          >
            {isDeleting ? "正在删除…" : "确认删除知识库"}
          </button>
        </div>
      </section>
    </div>
  );
}
