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

export function formatGeneratedAt(value: string): string {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) {
    return "";
  }
  const formatter = new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  return formatter.format(date);
}

function formatBucketLabel(min: number, max: number): string {
  return `${min.toFixed(1)}–${max.toFixed(1)}`;
}

function bucketShadeStep(min: number): number {
  if (min >= 0.8) {
    return 4;
  }
  if (min >= 0.6) {
    return 3;
  }
  if (min >= 0.4) {
    return 2;
  }
  if (min >= 0.2) {
    return 1;
  }
  return 0;
}

function mapDistribution(dashboard: QualityDashboardApi): QualityDistributionViewModel {
  const total = dashboard.quality.distribution.reduce((sum, bucket) => sum + bucket.document_count, 0);

  const buckets: QualityBucketViewModel[] = dashboard.quality.distribution.map((bucket) => ({
    uiKey: `${bucket.min}-${bucket.max}`,
    label: formatBucketLabel(bucket.min, bucket.max),
    countLabel: formatCount(bucket.document_count),
    ratio: total > 0 ? bucket.document_count / total : 0,
    shadeStep: bucketShadeStep(bucket.min),
  }));

  return {
    totalLabel: `${formatCount(total)} 份文档`,
    buckets,
  };
}

function scaleMetric(uiKey: string, label: string, value: number, hint?: string): MetricCardViewModel {
  return { uiKey, label, valueLabel: formatCount(value), hint };
}

export function mapQualityDashboardToViewModel(dashboard: QualityDashboardApi): QualityDashboardViewModel {
  const qualityAverageMetric: MetricCardViewModel = {
    uiKey: "average-quality-score",
    label: "平均质量分",
    valueLabel: dashboard.quality.average_score === null ? "—" : dashboard.quality.average_score.toFixed(2),
    hint: dashboard.quality.average_score === null ? "尚无已评分文档" : "文档级 quality_score 均值",
  };

  const distribution = mapDistribution(dashboard);
  const isEmpty =
    dashboard.scale.document_count === 0 &&
    dashboard.scale.chunk_count === 0 &&
    distribution.buckets.every((bucket) => bucket.ratio === 0);

  const processingTone = (metric: number): MetricTone => (metric > 0 ? "warning" : "neutral");

  return {
    isEmpty,
    updatedAtLabel: formatGeneratedAt(dashboard.generated_at),
    scaleMetrics: [
      scaleMetric("document-count", "文档数", dashboard.scale.document_count, "已入库且当前有效"),
      scaleMetric("chunk-count", "Chunk 数", dashboard.scale.chunk_count, "检索切片总量"),
      scaleMetric("tenant-count", "租户数", dashboard.scale.tenant_count, "隔离数据空间"),
    ],
    qualityAverageMetric,
    distribution,
    processingMetrics: [
      {
        uiKey: "parse-failed",
        label: "解析失败文档数",
        valueLabel: formatCount(dashboard.processing.parse_failed_document_count),
        hint: "解析失败已标记，不进入检索",
        tone: processingTone(dashboard.processing.parse_failed_document_count),
      },
      {
        uiKey: "dedup-hits",
        label: "去重命中数",
        valueLabel: formatCount(dashboard.processing.deduplication_hit_count),
        hint: "SimHash 近重复命中，已保留权威版本",
      },
    ],
  };
}
