"use client";

import { DocumentFailureState } from "./document-failure-state";
import { DocumentStatusBadge } from "./document-status-badge";
import type { DocumentProcessingTaskViewModel } from "./view-models";

export type DocumentProcessingTaskListProps = {
  tasks: readonly DocumentProcessingTaskViewModel[];
  emptyTitle?: string;
  emptyDescription?: string;
  onRetry?: (taskKey: string) => void;
  onVersionUpdate?: (taskKey: string) => void;
  onDelete?: (taskKey: string) => void;
};

function normalizeProgress(value: number): number {
  return Math.min(100, Math.max(0, value));
}

export function DocumentProcessingTaskList({
  tasks,
  emptyTitle = "暂无处理任务",
  emptyDescription = "选择资料后，处理任务会显示在这里。",
  onRetry,
  onVersionUpdate,
  onDelete,
}: DocumentProcessingTaskListProps) {
  if (tasks.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-[#cbd5e1] bg-white px-6 py-12 text-center">
        <h3 className="text-base font-semibold text-[#16213a]">{emptyTitle}</h3>
        <p className="mt-2 text-sm leading-6 text-[#60708b]">{emptyDescription}</p>
      </div>
    );
  }

  return (
    <ul className="space-y-3" aria-label="文档处理任务">
      {tasks.map((task) => {
        const progress = task.progressPercentage === undefined ? undefined : normalizeProgress(task.progressPercentage);

        return (
          <li key={task.uiKey} className="rounded-xl border border-[#dce3ec] bg-white p-5 shadow-panel">
            <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
              <div className="min-w-0">
                <h3 className="truncate text-sm font-semibold text-[#16213a]">{task.fileName}</h3>
                <p className="mt-1 text-xs text-[#60708b]">{task.fileMetaLabel}</p>
              </div>
              <DocumentStatusBadge status={task.status} />
            </div>

            <dl className="mt-4 grid gap-3 border-t border-[#e7ecf2] pt-4 text-xs sm:grid-cols-3">
              <div>
                <dt className="text-[#8491a6]">知识库</dt>
                <dd className="mt-1 font-medium text-[#42526b]">{task.knowledgeBaseLabel}</dd>
              </div>
              <div>
                <dt className="text-[#8491a6]">当前阶段</dt>
                <dd className="mt-1 font-medium text-[#42526b]">{task.stageLabel}</dd>
              </div>
              <div>
                <dt className="text-[#8491a6]">更新时间</dt>
                <dd className="mt-1 font-medium text-[#42526b]">{task.updatedTimeLabel}</dd>
              </div>
            </dl>

            {progress !== undefined ? (
              <div className="mt-4">
                <div className="mb-2 flex items-center justify-between text-xs text-[#60708b]">
                  <span>{task.progressLabel ?? "处理进度"}</span>
                  <span>{progress}%</span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-[#e7ecf2]" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}>
                  <div className="h-full rounded-full bg-[#0d8d88] transition-[width]" style={{ width: `${progress}%` }} />
                </div>
              </div>
            ) : null}

            {task.failure ? (
              <div className="mt-4">
                <DocumentFailureState failure={task.failure} onRetry={onRetry ? () => onRetry(task.uiKey) : undefined} />
              </div>
            ) : null}

            {task.versionUpdate || task.deletion ? (
              <div className="mt-4 flex flex-wrap justify-end gap-2 border-t border-[#e7ecf2] pt-4">
                {task.versionUpdate ? (
                  <button
                    type="button"
                    disabled={!task.versionUpdate.enabled || task.versionUpdate.pending || !onVersionUpdate}
                    onClick={onVersionUpdate ? () => onVersionUpdate(task.uiKey) : undefined}
                    className="rounded-lg border border-[#8ccdc9] bg-white px-3 py-2 text-xs font-semibold text-[#08736f] hover:bg-[#edf7f6] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {task.versionUpdate.pending ? "正在创建版本…" : "上传新版本"}
                  </button>
                ) : null}
                {task.deletion ? (
                <button
                  type="button"
                  disabled={!task.deletion.enabled || task.deletion.pending || !onDelete}
                  onClick={onDelete ? () => onDelete(task.uiKey) : undefined}
                  className="rounded-lg border border-[#e9a8a1] bg-white px-3 py-2 text-xs font-semibold text-[#912018] hover:bg-[#fff0ee] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {task.deletion.pending ? "正在删除…" : "删除文档"}
                </button>
                ) : null}
              </div>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
