import { request } from "@/lib/api/client";

import type {
  DataScaleMetricsApi,
  ProcessingMetricsApi,
  QualityBucketApi,
  QualityDashboardApi,
  QualityMetricsApi,
} from "./api-types";

const invalidDashboardContractMessage = "Dashboard response does not match the agreed contract";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasExactKeys(value: Record<string, unknown>, expectedKeys: readonly string[]): boolean {
  const actualKeys = Object.keys(value);
  return (
    actualKeys.length === expectedKeys.length &&
    expectedKeys.every((key) => Object.prototype.hasOwnProperty.call(value, key))
  );
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isScore(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;
}

function invalidContract(): never {
  throw new Error(invalidDashboardContractMessage);
}

function parseSourceTypeCounts(value: unknown): Readonly<Record<string, number>> {
  if (!isRecord(value) || !Object.values(value).every(isNonNegativeInteger)) {
    return invalidContract();
  }

  return Object.fromEntries(Object.entries(value)) as Record<string, number>;
}

function parseDataScale(value: unknown): DataScaleMetricsApi {
  if (
    !isRecord(value) ||
    !hasExactKeys(value, ["document_count", "chunk_count", "source_type_counts"]) ||
    !isNonNegativeInteger(value.document_count) ||
    !isNonNegativeInteger(value.chunk_count)
  ) {
    return invalidContract();
  }

  return {
    document_count: value.document_count,
    chunk_count: value.chunk_count,
    source_type_counts: parseSourceTypeCounts(value.source_type_counts),
  };
}

function parseBucket(value: unknown): QualityBucketApi {
  if (
    !isRecord(value) ||
    !hasExactKeys(value, ["label", "lower_bound", "upper_bound", "count"]) ||
    typeof value.label !== "string" ||
    !isScore(value.lower_bound) ||
    !isScore(value.upper_bound) ||
    !isNonNegativeInteger(value.count)
  ) {
    return invalidContract();
  }

  return {
    label: value.label,
    lower_bound: value.lower_bound,
    upper_bound: value.upper_bound,
    count: value.count,
  };
}

function parseQuality(value: unknown): QualityMetricsApi {
  if (
    !isRecord(value) ||
    !hasExactKeys(value, [
      "scored_document_count",
      "mean_score",
      "buckets",
      "low_quality_document_count",
    ]) ||
    !isNonNegativeInteger(value.scored_document_count) ||
    !(value.mean_score === null || isScore(value.mean_score)) ||
    !Array.isArray(value.buckets) ||
    !isNonNegativeInteger(value.low_quality_document_count)
  ) {
    return invalidContract();
  }

  return {
    scored_document_count: value.scored_document_count,
    mean_score: value.mean_score,
    buckets: value.buckets.map(parseBucket),
    low_quality_document_count: value.low_quality_document_count,
  };
}

function parseProcessing(value: unknown): ProcessingMetricsApi {
  if (
    !isRecord(value) ||
    !hasExactKeys(value, ["failed_document_count", "duplicate_document_count"]) ||
    !isNonNegativeInteger(value.failed_document_count) ||
    !isNonNegativeInteger(value.duplicate_document_count)
  ) {
    return invalidContract();
  }

  return {
    failed_document_count: value.failed_document_count,
    duplicate_document_count: value.duplicate_document_count,
  };
}

export function parseQualityDashboardResponse(value: unknown): QualityDashboardApi {
  if (
    !isRecord(value) ||
    !hasExactKeys(value, ["data_scale", "quality", "processing"])
  ) {
    return invalidContract();
  }

  return {
    data_scale: parseDataScale(value.data_scale),
    quality: parseQuality(value.quality),
    processing: parseProcessing(value.processing),
  };
}

export const qualityDashboardApi = {
  fetch: async (signal: AbortSignal): Promise<QualityDashboardApi> => {
    const payload = await request<unknown>("/admin/quality-dashboard", {
      method: "GET",
      cache: "no-store",
      signal,
    });

    return parseQualityDashboardResponse(payload);
  },
};
