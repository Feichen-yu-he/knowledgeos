export type MetricTone = "neutral" | "success" | "warning";

export type MetricCardViewModel = {
  uiKey: string;
  label: string;
  valueLabel: string;
  hint?: string;
  tone?: MetricTone;
};

export type QualityBucketViewModel = {
  uiKey: string;
  /** Band label such as "0.8–1.0". */
  label: string;
  countLabel: string;
  /** Share of the total document count, 0..1; drives the bar width. */
  ratio: number;
  /** 0..4 sequential shade step for the band. */
  shadeStep: number;
};

export type QualityDistributionViewModel = {
  totalLabel: string;
  buckets: QualityBucketViewModel[];
};

export type QualityDashboardViewModel = {
  isEmpty: boolean;
  updatedAtLabel: string;
  scaleMetrics: MetricCardViewModel[];
  qualityAverageMetric: MetricCardViewModel;
  distribution: QualityDistributionViewModel;
  processingMetrics: MetricCardViewModel[];
};
