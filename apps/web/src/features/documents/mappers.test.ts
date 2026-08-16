import { describe, expect, it } from "vitest";

import type { DocumentListApiItem, IngestionJobApiItem } from "./api-types";
import { mapDocumentToProcessingTaskViewModel } from "./mappers";

const document: DocumentListApiItem = {
  id: "b5d376cc-1e64-4d4f-9246-3ed09b24d555",
  knowledge_base_id: "4a9a6e0d-ad6f-4819-9b5a-bd734319e507",
  document_family_id: "e5a8e632-2bc6-4ce4-a4bb-f8c23c9f7643",
  original_filename: "architecture.pdf",
  mime_type: "application/pdf",
  file_size_bytes: 2048,
  status: "ready",
  version: 1,
  is_current: true,
  failure_reason: null,
  created_at: "2026-08-12T09:00:00Z",
  updated_at: "2026-08-12T09:00:00Z",
  latest_ingestion_job: null,
};

describe("document deletion view mapping", () => {
  it.each(["ready", "failed"] as const)("enables deletion for an authorized %s document", (status) => {
    expect(mapDocumentToProcessingTaskViewModel({ ...document, status }, "架构知识库", null, true).deletion).toEqual({
      enabled: true,
      pending: false,
    });
  });

  it("does not expose deletion for an unauthorized or deleted document", () => {
    expect(mapDocumentToProcessingTaskViewModel(document, "架构知识库", null, false).deletion).toBeUndefined();
    expect(mapDocumentToProcessingTaskViewModel({ ...document, status: "deleted" }, "架构知识库", null, true).deletion).toBeUndefined();
  });

  it("only exposes a new-version action for the current ready or failed document", () => {
    expect(mapDocumentToProcessingTaskViewModel(document, "架构知识库", null, true, null, true).versionUpdate).toEqual({
      enabled: true,
      pending: false,
    });
    expect(
      mapDocumentToProcessingTaskViewModel({ ...document, is_current: false }, "架构知识库", null, true, null, true)
        .versionUpdate,
    ).toBeUndefined();
  });
});

describe("document retry view mapping", () => {
  const failedJob: IngestionJobApiItem = {
    id: "11111111-1111-4111-8111-111111111111",
    document_id: document.id,
    job_type: "ingest",
    status: "failed",
    current_stage: "failed",
    progress: 100,
    retry_count: 3,
    max_retries: 3,
    error_code: "parse_failed",
    error_message: "Parser failed",
    created_at: "2026-08-12T09:00:00Z",
    started_at: "2026-08-12T09:00:01Z",
    completed_at: "2026-08-12T09:00:02Z",
  };

  it("enables manual retry for a failed document even when auto-recovery is exhausted", () => {
    const result = mapDocumentToProcessingTaskViewModel(
      { ...document, status: "failed", failure_reason: "Parser failed", latest_ingestion_job: failedJob },
      "架构知识库",
    );

    expect(result.failure?.retryEnabled).toBe(true);
  });

  it("does not enable retry when the latest task did not fail", () => {
    const result = mapDocumentToProcessingTaskViewModel(
      { ...document, status: "failed", latest_ingestion_job: { ...failedJob, status: "succeeded" } },
      "架构知识库",
    );

    expect(result.failure?.retryEnabled).toBe(false);
  });
});
