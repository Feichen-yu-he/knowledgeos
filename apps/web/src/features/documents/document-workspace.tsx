"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "@/features/auth";
import { knowledgeBaseApi } from "@/features/knowledge-base";
import type { KnowledgeBaseApiItem } from "@/features/knowledge-base";
import { isApiError } from "@/lib/api/client";

import { documentApi } from "./api";
import type { DocumentListApiItem } from "./api-types";
import { DocumentProcessingTaskList } from "./document-processing-task-list";
import { DocumentDeleteConfirmation } from "./document-delete-confirmation";
import { DocumentUploadPanel } from "./document-upload-panel";
import { documentUploadAccept, validateDocumentFile } from "./file-validation";
import { mapDocumentToProcessingTaskViewModel, mapFileToPendingViewModel } from "./mappers";

type LoadState = "loading" | "ready" | "error" | "forbidden" | "not-found";

function isApiStatus(error: unknown, status: number): boolean {
  return isApiError(error) && error.status === status;
}

function getActionErrorMessage(error: unknown, action: "upload" | "version" | "retry" | "delete"): string {
  const subject = action === "upload" ? "上传" : action === "version" ? "新版本上传" : action === "retry" ? "重试" : "删除";

  if (isApiStatus(error, 403)) {
    return `当前账号没有执行${subject}操作的权限。`;
  }

  if (isApiStatus(error, 404)) {
    return action === "upload" ? "目标知识库不存在或已不可访问。" : "目标文档或处理任务不存在，可能已被删除。";
  }

  if (isApiStatus(error, 409)) {
    if (action === "upload" || action === "version") {
      return "该文件与当前知识库状态冲突，请刷新列表后重试。";
    }

    return action === "retry"
      ? "当前任务状态不允许重试，请刷新列表查看最新状态。"
      : "仅处理成功或处理失败的文档可以删除，请刷新列表查看最新状态。";
  }

  if (isApiStatus(error, 413)) {
    return "文件超过服务端允许的大小，请选择更小的文件。";
  }

  if (isApiStatus(error, 415)) {
    return "服务端不支持该文件格式，请选择 PDF、DOCX、Markdown 或 TXT。";
  }

  if (error instanceof TypeError) {
    return `无法连接文档服务，${subject}未完成。`;
  }

  return `${subject}未完成，请稍后重试。`;
}

type StatusPanelProps = {
  title: string;
  description: string;
  actionLabel?: string;
  onAction?: () => void;
};

function StatusPanel({ title, description, actionLabel, onAction }: StatusPanelProps) {
  return (
    <div className="rounded-xl border border-[#dce3ec] bg-white px-6 py-10 text-center" role="status">
      <p className="text-sm font-semibold text-[#16213a]">{title}</p>
      <p className="mx-auto mt-2 max-w-lg text-sm leading-6 text-[#60708b]">{description}</p>
      {actionLabel && onAction ? (
        <button
          type="button"
          onClick={onAction}
          className="mt-5 rounded-lg border border-[#cbd5e1] px-4 py-2 text-sm font-medium text-[#42526b] hover:border-[#0d8d88] hover:text-[#08736f]"
        >
          {actionLabel}
        </button>
      ) : null}
    </div>
  );
}

export function DocumentWorkspace() {
  const { session, refreshSession } = useAuth();
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseApiItem[]>([]);
  const [knowledgeBaseState, setKnowledgeBaseState] = useState<LoadState>("loading");
  const [selectedKnowledgeBaseId, setSelectedKnowledgeBaseId] = useState<string>("");
  const [documents, setDocuments] = useState<DocumentListApiItem[]>([]);
  const [documentsKnowledgeBaseId, setDocumentsKnowledgeBaseId] = useState<string | null>(null);
  const [documentsState, setDocumentsState] = useState<LoadState>("loading");
  const [documentsReloadKey, setDocumentsReloadKey] = useState(0);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [fileValidationMessage, setFileValidationMessage] = useState<string | undefined>();
  const [isUploading, setIsUploading] = useState(false);
  const [replacementTarget, setReplacementTarget] = useState<DocumentListApiItem | null>(null);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [retryingDocumentId, setRetryingDocumentId] = useState<string | null>(null);
  const [documentPendingDeletion, setDocumentPendingDeletion] = useState<DocumentListApiItem | null>(null);
  const [deletingDocumentId, setDeletingDocumentId] = useState<string | null>(null);

  const applyKnowledgeBases = useCallback((items: KnowledgeBaseApiItem[]) => {
    setKnowledgeBases(items);
    setSelectedKnowledgeBaseId((currentId) =>
      currentId && items.some((item) => item.id === currentId) ? currentId : (items[0]?.id ?? ""),
    );
  }, []);

  useEffect(() => {
    let active = true;

    void knowledgeBaseApi
      .list()
      .then((response) => {
        if (active) {
          applyKnowledgeBases(response.items);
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

        setKnowledgeBaseState(isApiStatus(error, 403) ? "forbidden" : "error");
      });

    return () => {
      active = false;
    };
  }, [applyKnowledgeBases, refreshSession]);

  useEffect(() => {
    if (!selectedKnowledgeBaseId) {
      return;
    }

    let active = true;

    void documentApi
      .list(selectedKnowledgeBaseId)
      .then((response) => {
        if (active) {
          setDocuments(response.items);
          setDocumentsKnowledgeBaseId(selectedKnowledgeBaseId);
          setDocumentsState("ready");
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

        setDocuments([]);
        setDocumentsKnowledgeBaseId(selectedKnowledgeBaseId);
        setDocumentsState(
          isApiStatus(error, 403) ? "forbidden" : isApiStatus(error, 404) ? "not-found" : "error",
        );
      });

    return () => {
      active = false;
    };
  }, [documentsReloadKey, refreshSession, selectedKnowledgeBaseId]);

  const hasInFlightDocuments = documents.some(
    (document) =>
      document.status === "uploaded" ||
      document.status === "processing" ||
      document.latest_ingestion_job?.status === "queued" ||
      document.latest_ingestion_job?.status === "running",
  );

  useEffect(() => {
    if (!selectedKnowledgeBaseId || !hasInFlightDocuments) {
      return;
    }

    let active = true;
    const intervalId = window.setInterval(() => {
      void documentApi
        .list(selectedKnowledgeBaseId)
        .then((response) => {
          if (active) {
            setDocuments(response.items);
            setDocumentsKnowledgeBaseId(selectedKnowledgeBaseId);
            setDocumentsState("ready");
          }
        })
        .catch(() => {
          // Ignore transient polling failures; the next tick retries without disturbing the UI.
        });
    }, 3000);

    return () => {
      active = false;
      window.clearInterval(intervalId);
    };
  }, [selectedKnowledgeBaseId, hasInFlightDocuments]);

  const selectedKnowledgeBase = knowledgeBases.find((item) => item.id === selectedKnowledgeBaseId) ?? null;
  const selectedDocumentsState =
    selectedKnowledgeBaseId && documentsKnowledgeBaseId !== selectedKnowledgeBaseId ? "loading" : documentsState;
  const hasGlobalUploadRole =
    session?.roles.some((role) => role === "admin" || role === "knowledge_manager") ?? false;
  // This only controls presentation. The backend remains the final authorization boundary.
  const canUpload =
    hasGlobalUploadRole ||
    selectedKnowledgeBase?.member_role === "owner" ||
    selectedKnowledgeBase?.member_role === "editor";
  const canDelete = canUpload;

  const tasks = useMemo(
    () =>
      documents.map((document) =>
        mapDocumentToProcessingTaskViewModel(
          document,
          selectedKnowledgeBase?.name ?? "当前知识库",
          retryingDocumentId,
          canDelete,
          deletingDocumentId,
          canUpload,
          isUploading ? replacementTarget?.id : null,
        ),
      ),
    [canDelete, canUpload, deletingDocumentId, documents, isUploading, replacementTarget?.id, retryingDocumentId, selectedKnowledgeBase?.name],
  );
  const pendingFiles = selectedFile ? [mapFileToPendingViewModel(selectedFile, fileValidationMessage)] : [];

  function refreshDocuments() {
    setDocumentsKnowledgeBaseId(null);
    setDocumentsReloadKey((value) => value + 1);
  }

  function handleFilesSelected(files: readonly File[]) {
    const file = files[0] ?? null;
    setSelectedFile(file);
    setFileValidationMessage(file ? validateDocumentFile(file) : undefined);
    setUploadMessage(null);
    setActionError(null);
  }

  async function handleUpload() {
    if (!selectedKnowledgeBaseId || !selectedFile || fileValidationMessage || isUploading) {
      return;
    }

    setIsUploading(true);
    setUploadMessage("正在上传文件并创建处理任务，请勿重复提交。");
    setActionError(null);

    try {
      if (replacementTarget) {
        await documentApi.uploadVersion(replacementTarget.id, selectedFile);
      } else {
        await documentApi.upload(selectedKnowledgeBaseId, selectedFile);
      }
      setSelectedFile(null);
      setFileValidationMessage(undefined);
      setUploadMessage(
        replacementTarget
          ? "新版本已上传；旧版本会继续用于检索，直到新版本处理成功。"
          : "文件已上传，处理任务已进入队列。列表正在刷新。",
      );
      setReplacementTarget(null);
      refreshDocuments();
    } catch (error) {
      if (isApiStatus(error, 401)) {
        await refreshSession();
        return;
      }

      setUploadMessage(null);
      setActionError(getActionErrorMessage(error, replacementTarget ? "version" : "upload"));
    } finally {
      setIsUploading(false);
    }
  }

  function handleVersionUpdateRequested(documentId: string) {
    const document = documents.find((item) => item.id === documentId);
    if (!canUpload || !document || !document.is_current || (document.status !== "ready" && document.status !== "failed")) {
      return;
    }
    setSelectedFile(null);
    setFileValidationMessage(undefined);
    setActionError(null);
    setReplacementTarget(document);
    setUploadMessage(`正在为“${document.original_filename}”准备 v${document.version + 1}。请选择替换文件。`);
  }

  async function handleRetry(documentId: string) {
    if (retryingDocumentId) {
      return;
    }

    setRetryingDocumentId(documentId);
    setActionError(null);
    setUploadMessage(null);

    try {
      await documentApi.retry(documentId);
      setUploadMessage("新的处理任务已创建，文档列表正在刷新。");
      refreshDocuments();
    } catch (error) {
      if (isApiStatus(error, 401)) {
        await refreshSession();
        return;
      }

      setActionError(getActionErrorMessage(error, "retry"));
    } finally {
      setRetryingDocumentId(null);
    }
  }

  function handleDeleteRequested(documentId: string) {
    const document = documents.find((item) => item.id === documentId);

    if (!canDelete || !document || (document.status !== "ready" && document.status !== "failed")) {
      return;
    }

    setActionError(null);
    setUploadMessage(null);
    setDocumentPendingDeletion(document);
  }

  async function handleDeleteConfirmed() {
    if (!documentPendingDeletion || deletingDocumentId) {
      return;
    }

    const documentId = documentPendingDeletion.id;
    setDeletingDocumentId(documentId);
    setActionError(null);
    setUploadMessage(null);

    try {
      await documentApi.remove(documentId);
      setDocumentPendingDeletion(null);
      setUploadMessage("文档已删除，向量索引正在异步清理。原文件按软删除策略保留。");
      refreshDocuments();
    } catch (error) {
      if (isApiStatus(error, 401)) {
        await refreshSession();
        return;
      }

      setActionError(getActionErrorMessage(error, "delete"));
    } finally {
      setDeletingDocumentId(null);
    }
  }

  function renderDocuments() {
    if (!selectedKnowledgeBaseId) {
      return (
        <StatusPanel
          title="暂无可选知识库"
          description="当前账号还没有可访问的知识库。请先在知识库页面创建或申请访问。"
        />
      );
    }

    if (selectedDocumentsState === "loading") {
      return <StatusPanel title="正在加载文档" description="正在读取选中知识库的文档与最近处理任务。" />;
    }

    if (selectedDocumentsState === "forbidden") {
      return <StatusPanel title="无法查看文档" description="当前账号没有访问该知识库文档的权限。" />;
    }

    if (selectedDocumentsState === "not-found") {
      return <StatusPanel title="知识库不可用" description="目标知识库不存在，或已不在当前账号的可访问范围内。" />;
    }

    if (selectedDocumentsState === "error") {
      return (
        <StatusPanel
          title="文档列表加载失败"
          description="无法连接文档服务，或服务端返回的数据暂时不可用。"
          actionLabel="重新加载"
          onAction={refreshDocuments}
        />
      );
    }

    return (
      <DocumentProcessingTaskList
        tasks={tasks}
        emptyTitle="还没有文档"
        emptyDescription={canUpload ? "选择一个支持的文件上传，处理任务会显示在这里。" : "该知识库目前没有可查看的文档。"}
        onRetry={(documentId) => void handleRetry(documentId)}
        onVersionUpdate={handleVersionUpdateRequested}
        onDelete={(documentId) => handleDeleteRequested(documentId)}
      />
    );
  }

  if (knowledgeBaseState === "loading") {
    return <StatusPanel title="正在加载知识库" description="正在读取当前账号可访问的知识空间。" />;
  }

  if (knowledgeBaseState === "forbidden") {
    return <StatusPanel title="无法查看知识库" description="当前账号没有访问知识库列表的权限。" />;
  }

  if (knowledgeBaseState === "error") {
    return <StatusPanel title="知识库加载失败" description="无法连接知识库服务，请稍后重新进入页面。" />;
  }

  return (
    <div className="space-y-6">
      <section className="rounded-xl border border-[#dce3ec] bg-white p-5 shadow-panel" aria-labelledby="target-space-title">
        <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
          <div>
            <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">TARGET SPACE</p>
            <h2 id="target-space-title" className="mt-2 text-lg font-semibold text-[#16213a]">选择目标知识库</h2>
            <p className="mt-1 text-sm text-[#60708b]">文档与处理任务按知识库隔离展示。</p>
          </div>
          <label className="w-full md:max-w-sm">
            <span className="sr-only">目标知识库</span>
            <select
              value={selectedKnowledgeBaseId}
              disabled={isUploading || knowledgeBases.length === 0}
              onChange={(event) => {
                setSelectedKnowledgeBaseId(event.target.value);
                setSelectedFile(null);
                setFileValidationMessage(undefined);
                setUploadMessage(null);
                setActionError(null);
                setDocumentPendingDeletion(null);
                setReplacementTarget(null);
              }}
              className="w-full rounded-lg border border-[#cbd5e1] bg-white px-3.5 py-2.5 text-sm font-medium text-[#16213a] disabled:bg-[#f5f7fa]"
            >
              {knowledgeBases.length === 0 ? <option value="">暂无可访问知识库</option> : null}
              {knowledgeBases.map((item) => (
                <option key={item.id} value={item.id}>{item.name}</option>
              ))}
            </select>
          </label>
        </div>
      </section>

      {actionError ? (
        <p className="rounded-lg border border-[#f3d6ae] bg-[#fffaf3] px-4 py-3 text-sm text-[#8a4b08]" role="alert">
          {actionError}
        </p>
      ) : null}
      {uploadMessage ? (
        <p className="rounded-lg border border-[#b9dfdc] bg-[#edf7f6] px-4 py-3 text-sm text-[#08736f]" role="status">
          {uploadMessage}
        </p>
      ) : null}

      <div className={`grid gap-6 ${canUpload ? "xl:grid-cols-[minmax(320px,0.72fr)_minmax(0,1.28fr)]" : ""}`}>
        {canUpload ? (
          <DocumentUploadPanel
            files={pendingFiles}
            acceptedFormatLabel="PDF、DOCX、Markdown、TXT"
            title={replacementTarget ? `上传 v${replacementTarget.version + 1}` : "上传资料"}
            description={replacementTarget ? "新版本成功处理前，当前版本会继续提供检索证据。" : "选择一个文件上传，服务端接收后会创建异步处理任务。"}
            sizeLimitLabel="单个文件不超过 20 MiB"
            accept={documentUploadAccept}
            allowMultiple={false}
            disabled={isUploading || !selectedKnowledgeBaseId}
            uploadLabel={isUploading ? "正在上传…" : replacementTarget ? "上传新版本并开始处理" : "上传并开始处理"}
            onFilesSelected={handleFilesSelected}
            onRemoveFile={() => {
              setSelectedFile(null);
              setFileValidationMessage(undefined);
              setActionError(null);
              setReplacementTarget(null);
            }}
            onUpload={() => void handleUpload()}
          />
        ) : null}

        <section aria-labelledby="processing-list-title">
          <div className="mb-4 border-l-2 border-[#0d8d88] pl-4">
            <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">INGESTION TRACK</p>
            <h2 id="processing-list-title" className="mt-2 text-lg font-semibold text-[#16213a]">文档与最近任务</h2>
            <p className="mt-1 text-sm text-[#60708b]">任务状态由 Worker 更新；页面仅展示服务端返回结果。</p>
          </div>
          {renderDocuments()}
        </section>
      </div>

      {documentPendingDeletion ? (
        <DocumentDeleteConfirmation
          fileName={documentPendingDeletion.original_filename}
          isDeleting={deletingDocumentId === documentPendingDeletion.id}
          onCancel={() => setDocumentPendingDeletion(null)}
          onConfirm={() => void handleDeleteConfirmed()}
        />
      ) : null}
    </div>
  );
}
