import { describe, expect, it } from "vitest";

import {
  parseDeleteDocumentResponse,
  parseDocumentListResponse,
  parseIngestionJob,
  parseUploadDocumentResponse,
} from "./api";

const document = {
  id: "b5d376cc-1e64-4d4f-9246-3ed09b24d555",
  knowledge_base_id: "4a9a6e0d-ad6f-4819-9b5a-bd734319e507",
  document_family_id: "e5a8e632-2bc6-4ce4-a4bb-f8c23c9f7643",
  original_filename: "architecture.pdf",
  mime_type: "application/pdf",
  file_size_bytes: 2048,
  status: "uploaded",
  version: 1,
  is_current: true,
  failure_reason: null,
  created_at: "2026-08-12T09:00:00Z",
  updated_at: "2026-08-12T09:00:00+08:00",
};

const ingestionJob = {
  id: "9f45e53a-0482-410c-975f-ae5273634ac1",
  document_id: document.id,
  job_type: "ingest",
  status: "queued",
  current_stage: "queued",
  progress: 0,
  retry_count: 0,
  max_retries: 3,
  error_code: null,
  error_message: null,
  created_at: "2026-08-12T09:00:01Z",
  started_at: null,
  completed_at: null,
};

const latestIngestionJobRequiredFields = [
  "id",
  "document_id",
  "job_type",
  "status",
  "current_stage",
  "progress",
  "retry_count",
  "max_retries",
  "error_code",
  "error_message",
  "created_at",
  "started_at",
  "completed_at",
] as const;

const deleteResponse = {
  document: {
    id: document.id,
    status: "deleted",
  },
  ingestion_job: {
    id: "3c2d5a38-7b60-4fe6-8f23-1c2b8a6bf5f1",
    document_id: document.id,
    job_type: "delete",
    status: "queued",
    current_stage: "queued",
  },
};

describe("document API contract parsing", () => {
  it("parses the upload response document and ingestion job", () => {
    const response = { document, ingestion_job: ingestionJob };

    expect(parseUploadDocumentResponse(response)).toEqual(response);
  });

  it("parses the accepted soft-delete response", () => {
    expect(parseDeleteDocumentResponse(deleteResponse)).toEqual(deleteResponse);
  });

  it.each(["id", "document_id", "job_type", "status", "current_stage"] as const)(
    "rejects a soft-delete response missing ingestion_job.%s",
    (field) => {
      const invalidJob: Record<string, unknown> = { ...deleteResponse.ingestion_job };
      delete invalidJob[field];

      expect(() =>
        parseDeleteDocumentResponse({ ...deleteResponse, ingestion_job: invalidJob }),
      ).toThrow("Document response does not match the agreed contract");
    },
  );

  it("rejects a soft-delete response with mismatched document identifiers", () => {
    expect(() =>
      parseDeleteDocumentResponse({
        ...deleteResponse,
        ingestion_job: { ...deleteResponse.ingestion_job, document_id: ingestionJob.id },
      }),
    ).toThrow("Document response does not match the agreed contract");
  });

  it("parses a document list item with its latest ingestion job", () => {
    const response = { items: [{ ...document, latest_ingestion_job: ingestionJob }] };

    expect(parseDocumentListResponse(response)).toEqual(response);
  });

  it.each(latestIngestionJobRequiredFields)("rejects a list job missing %s", (field) => {
    const missingFieldJob: Record<string, unknown> = { ...ingestionJob };
    delete missingFieldJob[field];

    expect(() =>
      parseDocumentListResponse({ items: [{ ...document, latest_ingestion_job: missingFieldJob }] }),
    ).toThrow("Document response does not match the agreed contract");
  });

  it("rejects legacy stage when current_stage is absent", () => {
    const { current_stage: _currentStage, ...jobWithoutCurrentStage } = ingestionJob;

    expect(() =>
      parseDocumentListResponse({
        items: [{ ...document, latest_ingestion_job: { ...jobWithoutCurrentStage, stage: "queued" } }],
      }),
    ).toThrow("Document response does not match the agreed contract");
  });

  it("rejects a document missing a critical field", () => {
    const { original_filename: _filename, ...missingFilename } = document;

    expect(() =>
      parseDocumentListResponse({ items: [{ ...missingFilename, latest_ingestion_job: ingestionJob }] }),
    ).toThrow("Document response does not match the agreed contract");
  });

  it("rejects a list item missing latest_ingestion_job", () => {
    expect(() => parseDocumentListResponse({ items: [document] })).toThrow(
      "Document response does not match the agreed contract",
    );
  });

  it("rejects an ingestion job missing status", () => {
    const { status: _status, ...missingStatus } = ingestionJob;

    expect(() => parseIngestionJob(missingStatus)).toThrow(
      "Document response does not match the agreed contract",
    );
  });

  it("rejects a response whose job belongs to another document", () => {
    expect(() =>
      parseUploadDocumentResponse({
        document,
        ingestion_job: {
          ...ingestionJob,
          document_id: "26995661-cdf1-40ce-b069-e84157ed45ca",
        },
      }),
    ).toThrow("Document response does not match the agreed contract");
  });
});
