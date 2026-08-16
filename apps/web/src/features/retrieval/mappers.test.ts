import { describe, expect, it } from "vitest";

import { buildRetrievalSearchRequest, mapRetrievalResultToViewModel } from "./mappers";

describe("retrieval request mapping", () => {
  it("trims the query and removes duplicate knowledge base IDs", () => {
    const id = "1dffcd8b-a824-438e-8a93-6d85bfb25531";

    expect(buildRetrievalSearchRequest("  如何实现租户隔离？  ", [id, id])).toEqual({
      query: "如何实现租户隔离？",
      knowledge_base_ids: [id],
    });
  });

  it("uses an empty ID array for all server-authorized knowledge bases", () => {
    expect(buildRetrievalSearchRequest("检索全部范围", [])).toEqual({
      query: "检索全部范围",
      knowledge_base_ids: [],
    });
  });

  it("does not add internal retrieval parameters", () => {
    const request = buildRetrievalSearchRequest("公开检索", []);

    expect(Object.keys(request).sort()).toEqual(["knowledge_base_ids", "query"]);
  });

  it("uses the PostgreSQL-backed original filename instead of a chunk title", () => {
    const result = mapRetrievalResultToViewModel(
      {
        chunk_id: "a1b82987-ebd1-4bfa-bb0e-ad8c7fd38dbd",
        document_id: "5d76bcdd-9388-4fb8-a039-97360547b38f",
        knowledge_base_id: "1dffcd8b-a824-438e-8a93-6d85bfb25531",
        original_filename: "source-manual.pdf",
        score: 0.8,
        content: "evidence",
        title: "Chunk heading, not a filename",
        section_path: [],
        page_number: null,
        ordinal: 0,
        document_version: 1,
        source_type: "upload",
        mime_type: "application/pdf",
        content_hash: "a".repeat(64),
        embedding_model_version: "bge-m3-v1",
      },
      new Map(),
    );

    expect(result.titleText).toBe("source-manual.pdf");
  });
});
