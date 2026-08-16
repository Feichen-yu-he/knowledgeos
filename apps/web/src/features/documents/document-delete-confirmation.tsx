"use client";

export type DocumentDeleteConfirmationProps = {
  fileName: string;
  isDeleting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
};

export function DocumentDeleteConfirmation({
  fileName,
  isDeleting,
  onCancel,
  onConfirm,
}: DocumentDeleteConfirmationProps) {
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-[#101a30]/45 px-5" role="presentation">
      <section
        aria-describedby="document-delete-description"
        aria-labelledby="document-delete-title"
        aria-modal="true"
        className="w-full max-w-md rounded-xl border border-[#f0c9c4] bg-white p-6 shadow-xl"
        role="dialog"
      >
        <p className="text-xs font-semibold tracking-[0.12em] text-[#b42318]">DELETE DOCUMENT</p>
        <h2 id="document-delete-title" className="mt-2 text-lg font-semibold text-[#16213a]">
          删除“{fileName}”吗？
        </h2>
        <p id="document-delete-description" className="mt-3 text-sm leading-6 text-[#60708b]">
          文档将停止检索，向量索引会异步清理；原文件按软删除策略保留。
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
            {isDeleting ? "正在删除…" : "确认删除文档"}
          </button>
        </div>
      </section>
    </div>
  );
}
