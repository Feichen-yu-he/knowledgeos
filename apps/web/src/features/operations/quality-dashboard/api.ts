import type { QualityBucketApi, QualityDashboardApi } from "./api-types";
import { mockQualityDashboard } from "./mock-data";

const invalidDashboardContractMessage = "Dashboard response does not match the agreed contract";
const rfc3339Pattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isRfc3339(value: unknown): value is string {
  return typeof value === "string" && rfc3339Pattern.test(value) && Number.isFinite(Date.parse(value));
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isScore(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;
}

function parseBucket(value: unknown): QualityBucketApi {
  if (
    !isRecord(value) ||
    !isScore(value.min) ||
    !isScore(value.max) ||
    value.max <= value.min ||
    !isNonNegativeInteger(value.document_count)
  ) {
    throw new Error(invalidDashboardContractMessage);
  }

  return {
    min: value.min,
    max: value.max,
    document_count: value.document_count,
  };
}

export function parseQualityDashboardResponse(value: unknown): QualityDashboardApi {
  if (
    !isRecord(value) ||
    !isRfc3339(value.generated_at) ||
    !isRecord(value.scale) ||
    !isNonNegativeInteger(value.scale.document_count) ||
    !isNonNegativeInteger(value.scale.chunk_count) ||
    !isNonNegativeInteger(value.scale.tenant_count) ||
    !isRecord(value.quality) ||
    !(value.quality.average_score === null || isScore(value.quality.average_score)) ||
    !Array.isArray(value.quality.distribution) ||
    !isRecord(value.processing) ||
    !isNonNegativeInteger(value.processing.parse_failed_document_count) ||
    !isNonNegativeInteger(value.processing.deduplication_hit_count)
  ) {
    throw new Error(invalidDashboardContractMessage);
  }

  return {
    generated_at: value.generated_at,
    scale: {
      document_count: value.scale.document_count,
      chunk_count: value.scale.chunk_count,
      tenant_count: value.scale.tenant_count,
    },
    quality: {
      average_score: value.quality.average_score,
      distribution: value.quality.distribution.map(parseBucket),
    },
    processing: {
      parse_failed_document_count: value.processing.parse_failed_document_count,
      deduplication_hit_count: value.processing.deduplication_hit_count,
    },
  };
}

export const qualityDashboardApi = {
  /**
   * Dashboard data source. Renders the mock payload until the B window freezes
   * the operations API contract; at integration time replace the body with:
   *
   *   const payload = await request<unknown>("/operations/quality-dashboard", {
   *     method: "GET",
   *     cache: "no-store",
   *   });
   *   return parseQualityDashboardResponse(payload);
   */
  fetch: async (): Promise<QualityDashboardApi> => fetchQualityDashboardMock(),
};

export function fetchQualityDashboardMock(): Promise<QualityDashboardApi> {
  return Promise.resolve(mockQualityDashboard);
}
