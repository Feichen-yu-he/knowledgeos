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
  label: string;
  countLabel: string;
  /** Share of scored documents, clamped to 0..1; drives the bar width. */
  ratio: number;
  /** 0..3 score-position shade step. */
  shadeStep: number;
};

export type QualityDistributionViewModel = {
  totalLabel: string;
  buckets: QualityBucketViewModel[];
};

export type QualityDashboardViewModel = {
  isEmpty: boolean;
  scaleMetrics: MetricCardViewModel[];
  sourceTypeMetrics: MetricCardViewModel[];
  qualityMetrics: MetricCardViewModel[];
  distribution: QualityDistributionViewModel;
  processingMetrics: MetricCardViewModel[];
};
