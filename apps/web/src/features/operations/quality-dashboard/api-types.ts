export type DataScaleMetricsApi = {
  readonly document_count: number;
  readonly chunk_count: number;
  readonly source_type_counts: Readonly<Record<string, number>>;
};

export type QualityBucketApi = {
  readonly label: string;
  readonly lower_bound: number;
  readonly upper_bound: number;
  readonly count: number;
};

export type QualityMetricsApi = {
  readonly scored_document_count: number;
  readonly mean_score: number | null;
  readonly buckets: readonly QualityBucketApi[];
  readonly low_quality_document_count: number;
};

export type ProcessingMetricsApi = {
  readonly failed_document_count: number;
  readonly duplicate_document_count: number;
};

export type QualityDashboardApi = {
  readonly data_scale: DataScaleMetricsApi;
  readonly quality: QualityMetricsApi;
  readonly processing: ProcessingMetricsApi;
};
