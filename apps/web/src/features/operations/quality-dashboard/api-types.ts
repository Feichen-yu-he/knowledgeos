/**
 * Quality dashboard contract — C window draft while the B window freezes the
 * operations API contract. Field names mirror the data-engineering model
 * (documents.quality_score, document_chunks.parent_chunk_id, SimHash
 * deduplication counters). Tune to the frozen B contract at integration time.
 */

export type QualityBucketApi = {
  /** Inclusive lower bound of the score band, 0..1. */
  min: number;
  /** Exclusive upper bound of the score band, 0..1. */
  max: number;
  document_count: number;
};

export type QualityDashboardApi = {
  generated_at: string;
  scale: {
    document_count: number;
    chunk_count: number;
    tenant_count: number;
  };
  quality: {
    /** Mean document quality_score over scored documents, 0..1; null when none scored. */
    average_score: number | null;
    distribution: QualityBucketApi[];
  };
  processing: {
    parse_failed_document_count: number;
    deduplication_hit_count: number;
  };
};
