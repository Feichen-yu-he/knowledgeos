import { describe, expect, it } from "vitest";

import { parseRetrievalSearchResponse } from "./api";

const validResult = {
  chunk_id: "a1b82987-ebd1-4bfa-bb0e-ad8c7fd38dbd",
  document_id: "5d76bcdd-9388-4fb8-a039-97360547b38f",
  knowledge_base_id: "1dffcd8b-a824-438e-8a93-6d85bfb25531",
  original_filename: "KnowledgeOS 技术方案.pdf",
  score: 0.8734,
  content: "租户隔离由 API 层根据当前用户会话动态计算。",
  title: "KnowledgeOS 技术方案",
  section_path: ["安全设计", "租户隔离"],
  page_number: 8,
  ordinal: 12,
  document_version: 1,
  source_type: "upload",
  mime_type: "application/pdf",
  content_hash: "sha256:3f80f0b5",
  embedding_model_version: "bge-m3-v1",
};

describe("retrieval API contract parsing", () => {
  it("parses a valid evidence-only response", () => {
    const response = { trace_id: "trace-retrieval-001", results: [validResult] };

    expect(parseRetrievalSearchResponse(response)).toEqual(response);
  });

  it("accepts a successful empty result response", () => {
    const response = { trace_id: "trace-empty-scope", results: [] };

    expect(parseRetrievalSearchResponse(response)).toEqual(response);
  });

  it("rejects a result missing a critical field", () => {
    const { content: _content, ...missingContent } = validResult;

    expect(() =>
      parseRetrievalSearchResponse({ trace_id: "trace-invalid", results: [missingContent] }),
    ).toThrow("Retrieval response does not match the agreed contract");
  });

  it("rejects an invalid UUID", () => {
    expect(() =>
      parseRetrievalSearchResponse({
        trace_id: "trace-invalid-uuid",
        results: [{ ...validResult, knowledge_base_id: "not-a-uuid" }],
      }),
    ).toThrow("Retrieval response does not match the agreed contract");
  });

  it("rejects an unsupported source type", () => {
    expect(() =>
      parseRetrievalSearchResponse({
        trace_id: "trace-invalid-source",
        results: [{ ...validResult, source_type: "internal_connector" }],
      }),
    ).toThrow("Retrieval response does not match the agreed contract");
  });

  it("rejects an unsupported embedding model version", () => {
    expect(() =>
      parseRetrievalSearchResponse({
        trace_id: "trace-invalid-model",
        results: [{ ...validResult, embedding_model_version: "unknown-model" }],
      }),
    ).toThrow("Retrieval response does not match the agreed contract");
  });
});
