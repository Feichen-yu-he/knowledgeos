export type DocumentStatusApi = "uploaded" | "processing" | "ready" | "failed" | "deleted";

export type IngestionJobTypeApi = "ingest" | "reprocess" | "delete";

export type IngestionJobStatusApi = "queued" | "running" | "succeeded" | "failed";

export type DocumentApiItem = {
  id: string;
  knowledge_base_id: string;
  document_family_id: string;
  original_filename: string;
  mime_type: string;
  file_size_bytes: number;
  status: DocumentStatusApi;
  version: number;
  is_current: boolean;
  failure_reason: string | null;
  created_at: string;
  updated_at: string;
};

export type IngestionJobApiItem = {
  id: string;
  document_id: string;
  job_type: IngestionJobTypeApi;
  status: IngestionJobStatusApi;
  current_stage: string;
  progress: number;
  retry_count: number;
  max_retries: number;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
};

export type DocumentListApiItem = DocumentApiItem & {
  latest_ingestion_job: IngestionJobApiItem | null;
};

export type DocumentListApiResponse = {
  items: DocumentListApiItem[];
};

export type UploadDocumentApiResponse = {
  document: DocumentApiItem;
  ingestion_job: IngestionJobApiItem;
};

export type DeleteDocumentApiResponse = {
  document: Pick<DocumentApiItem, "id" | "status"> & { status: "deleted" };
  ingestion_job: Pick<IngestionJobApiItem, "id" | "document_id" | "job_type" | "status" | "current_stage"> & {
    job_type: "delete";
    status: "queued";
    current_stage: "queued";
  };
};
