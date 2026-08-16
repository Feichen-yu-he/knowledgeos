import { request } from "@/lib/api/client";

import type {
  DeleteDocumentApiResponse,
  DocumentApiItem,
  DocumentListApiItem,
  DocumentListApiResponse,
  DocumentStatusApi,
  IngestionJobApiItem,
  IngestionJobStatusApi,
  IngestionJobTypeApi,
  UploadDocumentApiResponse,
} from "./api-types";

const invalidDocumentContractMessage = "Document response does not match the agreed contract";
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const rfc3339Pattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && uuidPattern.test(value);
}

function isRfc3339(value: unknown): value is string {
  return typeof value === "string" && rfc3339Pattern.test(value) && Number.isFinite(Date.parse(value));
}

function isNullableRfc3339(value: unknown): value is string | null {
  return value === null || isRfc3339(value);
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isProgress(value: unknown): value is number {
  return isNonNegativeInteger(value) && value <= 100;
}

function isDocumentStatus(value: unknown): value is DocumentStatusApi {
  return value === "uploaded" || value === "processing" || value === "ready" || value === "failed" || value === "deleted";
}

function isIngestionJobType(value: unknown): value is IngestionJobTypeApi {
  return value === "ingest" || value === "reprocess" || value === "delete";
}

function isIngestionJobStatus(value: unknown): value is IngestionJobStatusApi {
  return value === "queued" || value === "running" || value === "succeeded" || value === "failed";
}

export function parseDocument(value: unknown): DocumentApiItem {
  if (
    !isRecord(value) ||
    !isUuid(value.id) ||
    !isUuid(value.knowledge_base_id) ||
    !isUuid(value.document_family_id) ||
    typeof value.original_filename !== "string" ||
    typeof value.mime_type !== "string" ||
    !isNonNegativeInteger(value.file_size_bytes) ||
    !isDocumentStatus(value.status) ||
    !isNonNegativeInteger(value.version) ||
    value.version < 1 ||
    typeof value.is_current !== "boolean" ||
    !(typeof value.failure_reason === "string" || value.failure_reason === null) ||
    !isRfc3339(value.created_at) ||
    !isRfc3339(value.updated_at)
  ) {
    throw new Error(invalidDocumentContractMessage);
  }

  return {
    id: value.id,
    knowledge_base_id: value.knowledge_base_id,
    document_family_id: value.document_family_id,
    original_filename: value.original_filename,
    mime_type: value.mime_type,
    file_size_bytes: value.file_size_bytes,
    status: value.status,
    version: value.version,
    is_current: value.is_current,
    failure_reason: value.failure_reason,
    created_at: value.created_at,
    updated_at: value.updated_at,
  };
}

export function parseIngestionJob(value: unknown): IngestionJobApiItem {
  if (
    !isRecord(value) ||
    !isUuid(value.id) ||
    !isUuid(value.document_id) ||
    !isIngestionJobType(value.job_type) ||
    !isIngestionJobStatus(value.status) ||
    typeof value.current_stage !== "string" ||
    !isProgress(value.progress) ||
    !isNonNegativeInteger(value.retry_count) ||
    !isNonNegativeInteger(value.max_retries) ||
    value.retry_count > value.max_retries ||
    !(typeof value.error_code === "string" || value.error_code === null) ||
    !(typeof value.error_message === "string" || value.error_message === null) ||
    !isRfc3339(value.created_at) ||
    !isNullableRfc3339(value.started_at) ||
    !isNullableRfc3339(value.completed_at)
  ) {
    throw new Error(invalidDocumentContractMessage);
  }

  return {
    id: value.id,
    document_id: value.document_id,
    job_type: value.job_type,
    status: value.status,
    current_stage: value.current_stage,
    progress: value.progress,
    retry_count: value.retry_count,
    max_retries: value.max_retries,
    error_code: value.error_code,
    error_message: value.error_message,
    created_at: value.created_at,
    started_at: value.started_at,
    completed_at: value.completed_at,
  };
}

function parseDocumentListItem(value: unknown): DocumentListApiItem {
  if (!isRecord(value) || !("latest_ingestion_job" in value)) {
    throw new Error(invalidDocumentContractMessage);
  }

  const document = parseDocument(value);
  const latestIngestionJob = value.latest_ingestion_job === null ? null : parseIngestionJob(value.latest_ingestion_job);

  if (latestIngestionJob && latestIngestionJob.document_id !== document.id) {
    throw new Error(invalidDocumentContractMessage);
  }

  return {
    ...document,
    latest_ingestion_job: latestIngestionJob,
  };
}

export function parseDocumentListResponse(value: unknown): DocumentListApiResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new Error(invalidDocumentContractMessage);
  }

  return { items: value.items.map(parseDocumentListItem) };
}

export function parseUploadDocumentResponse(value: unknown): UploadDocumentApiResponse {
  if (!isRecord(value) || !("document" in value) || !("ingestion_job" in value)) {
    throw new Error(invalidDocumentContractMessage);
  }

  const document = parseDocument(value.document);
  const ingestionJob = parseIngestionJob(value.ingestion_job);

  if (ingestionJob.document_id !== document.id) {
    throw new Error(invalidDocumentContractMessage);
  }

  return { document, ingestion_job: ingestionJob };
}

export function parseDeleteDocumentResponse(value: unknown): DeleteDocumentApiResponse {
  if (!isRecord(value) || !isRecord(value.document) || !isRecord(value.ingestion_job)) {
    throw new Error(invalidDocumentContractMessage);
  }

  const document = value.document;
  const ingestionJob = value.ingestion_job;

  if (
    !isUuid(document.id) ||
    document.status !== "deleted" ||
    !isUuid(ingestionJob.id) ||
    !isUuid(ingestionJob.document_id) ||
    ingestionJob.document_id !== document.id ||
    ingestionJob.job_type !== "delete" ||
    ingestionJob.status !== "queued" ||
    ingestionJob.current_stage !== "queued"
  ) {
    throw new Error(invalidDocumentContractMessage);
  }

  return {
    document: { id: document.id, status: document.status },
    ingestion_job: {
      id: ingestionJob.id,
      document_id: ingestionJob.document_id,
      job_type: ingestionJob.job_type,
      status: ingestionJob.status,
      current_stage: ingestionJob.current_stage,
    },
  };
}

export const documentApi = {
  list: async (knowledgeBaseId: string): Promise<DocumentListApiResponse> => {
    const payload = await request<unknown>(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/documents`, {
      method: "GET",
      cache: "no-store",
    });

    return parseDocumentListResponse(payload);
  },
  upload: async (knowledgeBaseId: string, file: File): Promise<UploadDocumentApiResponse> => {
    const body = new FormData();
    body.append("file", file);
    const payload = await request<unknown>(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/documents`, {
      method: "POST",
      body,
    });

    return parseUploadDocumentResponse(payload);
  },
  uploadVersion: async (documentId: string, file: File): Promise<UploadDocumentApiResponse> => {
    const body = new FormData();
    body.append("file", file);
    const payload = await request<unknown>(`/documents/${encodeURIComponent(documentId)}/versions`, {
      method: "POST",
      body,
    });

    return parseUploadDocumentResponse(payload);
  },
  retry: async (documentId: string): Promise<IngestionJobApiItem> => {
    const payload = await request<unknown>(`/documents/${encodeURIComponent(documentId)}/ingestion-jobs/retry`, {
      method: "POST",
    });

    return parseIngestionJob(payload);
  },
  remove: async (documentId: string): Promise<DeleteDocumentApiResponse> => {
    const payload = await request<unknown>(`/documents/${encodeURIComponent(documentId)}`, {
      method: "DELETE",
    });

    return parseDeleteDocumentResponse(payload);
  },
};
