import type { QualityDashboardApi } from "./api-types";
import type {
  MetricCardViewModel,
  MetricTone,
  QualityBucketViewModel,
  QualityDashboardViewModel,
  QualityDistributionViewModel,
} from "./view-models";

const numberFormatter = new Intl.NumberFormat("zh-CN");

export function formatCount(value: number): string {
  return numberFormatter.format(value);
}

function bucketShadeStep(lowerBound: number): number {
  if (lowerBound >= 0.75) {
    return 3;
  }
  if (lowerBound >= 0.5) {
    return 2;
  }
  if (lowerBound >= 0.25) {
    return 1;
  }
  return 0;
}

function mapDistribution(dashboard: QualityDashboardApi): QualityDistributionViewModel {
  const scoredDocumentCount = dashboard.quality.scored_document_count;
  const buckets: QualityBucketViewModel[] = dashboard.quality.buckets.map((bucket) => ({
    uiKey: `${bucket.label}:${bucket.lower_bound}:${bucket.upper_bound}`,
    label: bucket.label,
    countLabel: formatCount(bucket.count),
    ratio:
      scoredDocumentCount > 0 ? Math.min(bucket.count / scoredDocumentCount, 1) : 0,
    shadeStep: bucketShadeStep(bucket.lower_bound),
  }));

  return {
    totalLabel: `${formatCount(scoredDocumentCount)} 份已评分文档`,
    buckets,
  };
}

function metric(
  uiKey: string,
  label: string,
  value: number,
  hint?: string,
  tone?: MetricTone,
): MetricCardViewModel {
  return { uiKey, label, valueLabel: formatCount(value), hint, tone };
}

function warningWhenPositive(value: number): MetricTone {
  return value > 0 ? "warning" : "neutral";
}

function isEmptyDashboard(dashboard: QualityDashboardApi): boolean {
  return (
    dashboard.data_scale.document_count === 0 &&
    dashboard.data_scale.chunk_count === 0 &&
    Object.values(dashboard.data_scale.source_type_counts).every((count) => count === 0) &&
    dashboard.quality.scored_document_count === 0 &&
    dashboard.quality.mean_score === null &&
    dashboard.quality.low_quality_document_count === 0 &&
    dashboard.quality.buckets.every((bucket) => bucket.count === 0) &&
    dashboard.processing.failed_document_count === 0 &&
    dashboard.processing.duplicate_document_count === 0
  );
}

export function mapQualityDashboardToViewModel(
  dashboard: QualityDashboardApi,
): QualityDashboardViewModel {
  const sourceTypeMetrics = Object.entries(dashboard.data_scale.source_type_counts)
    .sort(([left], [right]) => (left < right ? -1 : left > right ? 1 : 0))
    .map(([sourceType, count]) =>
      metric(`source-type:${sourceType}`, sourceType, count, "有效文档来源类型"),
    );

  const meanScoreMetric: MetricCardViewModel = {
    uiKey: "mean-quality-score",
    label: "平均质量分",
    valueLabel:
      dashboard.quality.mean_score === null
        ? "暂无评分"
        : dashboard.quality.mean_score.toFixed(2),
    hint:
      dashboard.quality.mean_score === null
        ? "当前文档尚未产生质量评分"
        : "已评分文档的质量分均值",
  };

  return {
    isEmpty: isEmptyDashboard(dashboard),
    scaleMetrics: [
      metric("document-count", "文档数", dashboard.data_scale.document_count, "当前有效文档"),
      metric("chunk-count", "Chunk 数", dashboard.data_scale.chunk_count, "有效文档的检索切片"),
    ],
    sourceTypeMetrics,
    qualityMetrics: [
      metric(
        "scored-document-count",
        "已评分文档数",
        dashboard.quality.scored_document_count,
        "具有质量评分的有效文档",
      ),
      meanScoreMetric,
      metric(
        "low-quality-document-count",
        "低质量文档数",
        dashboard.quality.low_quality_document_count,
        "质量分低于 0.5",
        warningWhenPositive(dashboard.quality.low_quality_document_count),
      ),
    ],
    distribution: mapDistribution(dashboard),
    processingMetrics: [
      metric(
        "failed-document-count",
        "失败文档数",
        dashboard.processing.failed_document_count,
        "当前处于失败状态的有效文档",
        warningWhenPositive(dashboard.processing.failed_document_count),
      ),
      metric(
        "duplicate-document-count",
        "重复文档数",
        dashboard.processing.duplicate_document_count,
        "入库时被判定为近重复的文档",
      ),
    ],
  };
}
