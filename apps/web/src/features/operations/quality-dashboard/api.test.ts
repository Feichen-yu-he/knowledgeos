import { describe, expect, it } from "vitest";

import { parseQualityDashboardResponse } from "./api";
import { fastApiQualityDashboardResponse } from "./test-fixtures";

const invalidContractMessage = "Dashboard response does not match the agreed contract";

describe("parseQualityDashboardResponse", () => {
  it("parses the complete FastAPI dashboard response", () => {
    expect(parseQualityDashboardResponse(fastApiQualityDashboardResponse)).toEqual(
      fastApiQualityDashboardResponse,
    );
  });

  it("accepts a null mean score", () => {
    expect(
      parseQualityDashboardResponse({
        ...fastApiQualityDashboardResponse,
        quality: { ...fastApiQualityDashboardResponse.quality, mean_score: null },
      }).quality.mean_score,
    ).toBeNull();
  });

  it("accepts any number of valid buckets", () => {
    const dashboard = parseQualityDashboardResponse({
      ...fastApiQualityDashboardResponse,
      quality: {
        ...fastApiQualityDashboardResponse.quality,
        buckets: [fastApiQualityDashboardResponse.quality.buckets[0]],
      },
    });

    expect(dashboard.quality.buckets).toHaveLength(1);
  });

  it("rejects a payload missing the processing section", () => {
    const { processing: _processing, ...broken } = fastApiQualityDashboardResponse;
    expect(() => parseQualityDashboardResponse(broken)).toThrow(invalidContractMessage);
  });

  it.each([
    ["top level", { ...fastApiQualityDashboardResponse, generated_at: "2026-08-17T10:00:00Z" }],
    [
      "data scale",
      {
        ...fastApiQualityDashboardResponse,
        data_scale: { ...fastApiQualityDashboardResponse.data_scale, tenant_count: 1 },
      },
    ],
    [
      "quality",
      {
        ...fastApiQualityDashboardResponse,
        quality: { ...fastApiQualityDashboardResponse.quality, average_score: 0.5 },
      },
    ],
    [
      "bucket",
      {
        ...fastApiQualityDashboardResponse,
        quality: {
          ...fastApiQualityDashboardResponse.quality,
          buckets: [
            { ...fastApiQualityDashboardResponse.quality.buckets[0], document_count: 0 },
          ],
        },
      },
    ],
    [
      "processing",
      {
        ...fastApiQualityDashboardResponse,
        processing: { ...fastApiQualityDashboardResponse.processing, deduplication_hit_count: 1 },
      },
    ],
  ])("rejects unknown fields in the %s object", (_location, payload) => {
    expect(() => parseQualityDashboardResponse(payload)).toThrow(invalidContractMessage);
  });

  it.each([
    [
      "document count",
      {
        ...fastApiQualityDashboardResponse,
        data_scale: { ...fastApiQualityDashboardResponse.data_scale, document_count: -1 },
      },
    ],
    [
      "source type count",
      {
        ...fastApiQualityDashboardResponse,
        data_scale: {
          ...fastApiQualityDashboardResponse.data_scale,
          source_type_counts: { upload: 1.5 },
        },
      },
    ],
    [
      "scored document count",
      {
        ...fastApiQualityDashboardResponse,
        quality: { ...fastApiQualityDashboardResponse.quality, scored_document_count: -1 },
      },
    ],
    [
      "bucket count",
      {
        ...fastApiQualityDashboardResponse,
        quality: {
          ...fastApiQualityDashboardResponse.quality,
          buckets: [{ ...fastApiQualityDashboardResponse.quality.buckets[0], count: -1 }],
        },
      },
    ],
    [
      "failed document count",
      {
        ...fastApiQualityDashboardResponse,
        processing: { ...fastApiQualityDashboardResponse.processing, failed_document_count: 1.5 },
      },
    ],
  ])("rejects an invalid non-negative integer for %s", (_field, payload) => {
    expect(() => parseQualityDashboardResponse(payload)).toThrow(invalidContractMessage);
  });

  it.each([
    [
      "mean score",
      {
        ...fastApiQualityDashboardResponse,
        quality: { ...fastApiQualityDashboardResponse.quality, mean_score: 1.01 },
      },
    ],
    [
      "lower bound",
      {
        ...fastApiQualityDashboardResponse,
        quality: {
          ...fastApiQualityDashboardResponse.quality,
          buckets: [{ ...fastApiQualityDashboardResponse.quality.buckets[0], lower_bound: -0.01 }],
        },
      },
    ],
    [
      "upper bound",
      {
        ...fastApiQualityDashboardResponse,
        quality: {
          ...fastApiQualityDashboardResponse.quality,
          buckets: [{ ...fastApiQualityDashboardResponse.quality.buckets[0], upper_bound: 1.01 }],
        },
      },
    ],
  ])("rejects an out-of-range 0..1 value for %s", (_field, payload) => {
    expect(() => parseQualityDashboardResponse(payload)).toThrow(invalidContractMessage);
  });
});
