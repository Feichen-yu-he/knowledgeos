export type RetrievalSearchRequest = {
  query: string;
  knowledge_base_ids?: string[];
};

export type RetrievalSourceType = "upload";

export type RetrievalEmbeddingModelVersion = "bge-m3-v1";

export type RetrievalSearchResultApi = {
  chunk_id: string;
  document_id: string;
  knowledge_base_id: string;
  original_filename: string;
  score: number;
  content: string;
  title: string | null;
  section_path: string[];
  page_number: number | null;
  ordinal: number;
  document_version: number;
  source_type: RetrievalSourceType;
  mime_type: string;
  content_hash: string;
  embedding_model_version: RetrievalEmbeddingModelVersion;
};

export type RetrievalSearchResponse = {
  trace_id: string;
  results: RetrievalSearchResultApi[];
};
