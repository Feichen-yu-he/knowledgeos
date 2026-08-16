import { request } from "@/lib/api/client";

import type {
  RetrievalSearchRequest,
  RetrievalSearchResponse,
  RetrievalSearchResultApi,
} from "./api-types";

const invalidRetrievalContractMessage = "Retrieval response does not match the agreed contract";
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && uuidPattern.test(value);
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isPositiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

function parseRetrievalResult(value: unknown): RetrievalSearchResultApi {
  if (
    !isRecord(value) ||
    !isUuid(value.chunk_id) ||
    !isUuid(value.document_id) ||
    !isUuid(value.knowledge_base_id) ||
    typeof value.original_filename !== "string" ||
    !value.original_filename.trim() ||
    typeof value.score !== "number" ||
    !Number.isFinite(value.score) ||
    typeof value.content !== "string" ||
    !(typeof value.title === "string" || value.title === null) ||
    !Array.isArray(value.section_path) ||
    !value.section_path.every((section) => typeof section === "string") ||
    !(value.page_number === null || isPositiveInteger(value.page_number)) ||
    !isNonNegativeInteger(value.ordinal) ||
    !isPositiveInteger(value.document_version) ||
    value.source_type !== "upload" ||
    typeof value.mime_type !== "string" ||
    typeof value.content_hash !== "string" ||
    value.embedding_model_version !== "bge-m3-v1"
  ) {
    throw new Error(invalidRetrievalContractMessage);
  }

  return {
    chunk_id: value.chunk_id,
    document_id: value.document_id,
    knowledge_base_id: value.knowledge_base_id,
    original_filename: value.original_filename,
    score: value.score,
    content: value.content,
    title: value.title,
    section_path: value.section_path,
    page_number: value.page_number,
    ordinal: value.ordinal,
    document_version: value.document_version,
    source_type: value.source_type,
    mime_type: value.mime_type,
    content_hash: value.content_hash,
    embedding_model_version: value.embedding_model_version,
  };
}

export function parseRetrievalSearchResponse(value: unknown): RetrievalSearchResponse {
  if (!isRecord(value) || typeof value.trace_id !== "string" || !value.trace_id.trim() || !Array.isArray(value.results)) {
    throw new Error(invalidRetrievalContractMessage);
  }

  return {
    trace_id: value.trace_id,
    results: value.results.map(parseRetrievalResult),
  };
}

export const retrievalApi = {
  search: async (input: RetrievalSearchRequest): Promise<RetrievalSearchResponse> => {
    const payload = await request<unknown>("/retrievals/search", {
      method: "POST",
      body: input,
    });

    return parseRetrievalSearchResponse(payload);
  },
};
