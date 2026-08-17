import type { QualityDashboardApi } from "./api-types";

/**
 * Sample dashboard payload used to render the page skeleton while the B window
 * freezes the operations API contract. Replace `fetchQualityDashboard` in
 * `api.ts` with the real request at integration time.
 */
export const mockQualityDashboard: QualityDashboardApi = {
  generated_at: "2026-08-17T10:00:00Z",
  scale: {
    document_count: 128,
    chunk_count: 1460,
    tenant_count: 3,
  },
  quality: {
    average_score: 0.74,
    distribution: [
      { min: 0, max: 0.2, document_count: 5 },
      { min: 0.2, max: 0.4, document_count: 12 },
      { min: 0.4, max: 0.6, document_count: 18 },
      { min: 0.6, max: 0.8, document_count: 41 },
      { min: 0.8, max: 1.0, document_count: 52 },
    ],
  },
  processing: {
    parse_failed_document_count: 7,
    deduplication_hit_count: 23,
  },
};
