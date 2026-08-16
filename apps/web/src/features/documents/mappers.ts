import type { DocumentListApiItem, DocumentStatusApi, IngestionJobApiItem } from "./api-types";
import type { DocumentProcessingTaskViewModel, DocumentStatusViewModel, PendingDocumentFileViewModel } from "./view-models";

const documentStatusMap: Record<DocumentStatusApi, DocumentStatusViewModel> = {
  uploaded: { statusLabel: "已上传", tone: "info", assistiveText: "文件已接收，等待处理任务执行。" },
  processing: { statusLabel: "处理中", tone: "warning", assistiveText: "Worker 正在执行文档处理。" },
  ready: { statusLabel: "处理成功", tone: "success", assistiveText: "文档已完成处理。" },
  failed: { statusLabel: "处理失败", tone: "danger", assistiveText: "处理失败，可查看原因并重试。" },
  deleted: { statusLabel: "已删除", tone: "neutral", assistiveText: "文档已被标记为删除。" },
};

const stageLabels: Record<string, string> = {
  queued: "等待处理",
  parsing: "解析文件",
  chunking: "内容切分",
  embedding: "生成向量",
  indexing: "写入索引",
  completed: "处理完成",
  failed: "处理失败",
};

function formatBytes(value: number): string {
  if (value < 1024) {
    return `${value} B`;
  }

  if (value < 1024 * 1024) {
    return `${(value / 1024).toFixed(1)} KiB`;
  }

  return `${(value / (1024 * 1024)).toFixed(1)} MiB`;
}

function formatUpdatedTime(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function getJobUpdatedTime(job: IngestionJobApiItem): string {
  return job.completed_at ?? job.started_at ?? job.created_at;
}

export function mapDocumentToProcessingTaskViewModel(
  item: DocumentListApiItem,
  knowledgeBaseLabel: string,
  retryingDocumentId?: string | null,
  canDelete?: boolean,
  deletingDocumentId?: string | null,
  canUpdateVersion?: boolean,
  updatingDocumentId?: string | null,
): DocumentProcessingTaskViewModel {
  const job = item.latest_ingestion_job;
  const failed = item.status === "failed" || job?.status === "failed";
  const failureReason = job?.error_message?.trim() || item.failure_reason?.trim() || "处理任务未提供具体失败原因。";
  // The API allows a manual retry whenever the document and its latest task are both failed;
  // retry_count/max_retries only bound the worker's automatic recovery, not manual retries.
  const retryEnabled = Boolean(job && item.status === "failed" && job.status === "failed");

  return {
    uiKey: item.id,
    fileName: item.original_filename,
    fileMetaLabel: `v${item.version}${item.is_current ? " · 当前版本" : " · 历史版本"} · ${formatBytes(item.file_size_bytes)} · ${item.mime_type || "未知格式"}`,
    knowledgeBaseLabel,
    stageLabel: job ? (stageLabels[job.current_stage] ?? job.current_stage) : "尚无处理任务",
    updatedTimeLabel: formatUpdatedTime(job ? getJobUpdatedTime(job) : item.updated_at),
    status: failed
      ? { statusLabel: "处理失败", tone: "danger", assistiveText: "文档或最近一次任务处理失败。" }
      : documentStatusMap[item.status],
    progressPercentage: job && (job.status === "queued" || job.status === "running") ? job.progress : undefined,
    progressLabel: job?.status === "queued" ? "排队进度" : "处理进度",
    failure: failed
      ? {
          reasonText: failureReason,
          supportingText: retryEnabled
            ? "可重新创建处理任务再次尝试。"
            : "当前状态不允许重试，或服务端未提供可重试任务。",
          retryLabel: "重试处理",
          retryEnabled,
          retryPending: retryingDocumentId === item.id,
        }
      : undefined,
    versionUpdate:
      canUpdateVersion && item.is_current && (item.status === "ready" || item.status === "failed")
        ? { enabled: true, pending: updatingDocumentId === item.id }
        : undefined,
    deletion:
      canDelete && (item.status === "ready" || item.status === "failed")
        ? { enabled: true, pending: deletingDocumentId === item.id }
        : undefined,
  };
}

export function mapFileToPendingViewModel(file: File, validationMessage?: string): PendingDocumentFileViewModel {
  return {
    uiKey: `${file.name}-${file.size}-${file.lastModified}`,
    fileName: file.name,
    fileSizeLabel: formatBytes(file.size),
    validationMessage,
  };
}
