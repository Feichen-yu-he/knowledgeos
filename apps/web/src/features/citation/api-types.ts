/**
 * Citation shape from the frozen conversation OpenAPI contract
 * (packages/contracts/conversations-api.openapi.v1.json).
 *
 * Internal document/chunk object ids, tenant ids and model tokens are never
 * part of this payload; the frontend must not render any such identifier.
 */
export type CitationApi = {
  /** Stable per-message evidence id (E1, E2, ...) assigned by the RAG run. */
  evidence_id: string;
  original_filename: string | null;
  document_version: number;
  section_path: string[] | null;
  page_number: number | null;
  title: string | null;
  /** Chunk text frozen at answer time. */
  chunk_snapshot: string;
  ordinal: number;
};
