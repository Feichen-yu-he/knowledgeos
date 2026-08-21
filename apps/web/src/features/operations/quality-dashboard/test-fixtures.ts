/**
 * Exact response shape asserted by
 * apps/api/tests/test_quality_dashboard_routes.py::test_quality_dashboard_metrics.
 * This module is imported by tests only; production code must not depend on it.
 */
export const fastApiQualityDashboardResponse = {
  data_scale: {
    document_count: 5,
    chunk_count: 4,
    source_type_counts: {
      upload: 4,
      connector: 1,
    },
  },
  quality: {
    scored_document_count: 3,
    mean_score: (0.9 + 0.4 + 0.6) / 3,
    buckets: [
      { label: "0.00-0.25", lower_bound: 0, upper_bound: 0.25, count: 0 },
      { label: "0.25-0.50", lower_bound: 0.25, upper_bound: 0.5, count: 1 },
      { label: "0.50-0.75", lower_bound: 0.5, upper_bound: 0.75, count: 1 },
      { label: "0.75-1.00", lower_bound: 0.75, upper_bound: 1, count: 1 },
    ],
    low_quality_document_count: 1,
  },
  processing: {
    failed_document_count: 2,
    duplicate_document_count: 1,
  },
} as const;

export const emptyQualityDashboardResponse = {
  data_scale: {
    document_count: 0,
    chunk_count: 0,
    source_type_counts: {},
  },
  quality: {
    scored_document_count: 0,
    mean_score: null,
    buckets: [
      { label: "0.00-0.25", lower_bound: 0, upper_bound: 0.25, count: 0 },
      { label: "0.25-0.50", lower_bound: 0.25, upper_bound: 0.5, count: 0 },
      { label: "0.50-0.75", lower_bound: 0.5, upper_bound: 0.75, count: 0 },
      { label: "0.75-1.00", lower_bound: 0.75, upper_bound: 1, count: 0 },
    ],
    low_quality_document_count: 0,
  },
  processing: {
    failed_document_count: 0,
    duplicate_document_count: 0,
  },
} as const;

export const unscoredQualityDashboardResponse = {
  ...emptyQualityDashboardResponse,
  data_scale: {
    document_count: 2,
    chunk_count: 5,
    source_type_counts: { upload: 2 },
  },
} as const;
