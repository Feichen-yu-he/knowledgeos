import { describe, expect, it } from "vitest";

import { mapQualityDashboardToViewModel } from "./mappers";
import { mockQualityDashboard } from "./mock-data";

const emptyDashboard = {
  generated_at: "2026-08-17T10:00:00Z",
  scale: { document_count: 0, chunk_count: 0, tenant_count: 1 },
  quality: { average_score: null, distribution: [] },
  processing: { parse_failed_document_count: 0, deduplication_hit_count: 0 },
};

describe("mapQualityDashboardToViewModel", () => {
  it("maps scale, quality and processing metrics", () => {
    const viewModel = mapQualityDashboardToViewModel(mockQualityDashboard);

    expect(viewModel.isEmpty).toBe(false);
    expect(viewModel.scaleMetrics.map((metric) => metric.valueLabel)).toEqual(["128", "1,460", "3"]);
    expect(viewModel.qualityAverageMetric).toMatchObject({ valueLabel: "0.74", label: "平均质量分" });
    expect(viewModel.processingMetrics.map((metric) => metric.label)).toEqual(["解析失败文档数", "去重命中数"]);
    expect(viewModel.updatedAtLabel.length).toBeGreaterThan(0);
  });

  it("maps distribution buckets with labels, counts and ratios", () => {
    const { distribution } = mapQualityDashboardToViewModel(mockQualityDashboard);

    expect(distribution.totalLabel).toBe("128 份文档");
    expect(distribution.buckets).toHaveLength(5);
    expect(distribution.buckets[0]).toMatchObject({ label: "0.0–0.2", countLabel: "5", shadeStep: 0 });
    expect(distribution.buckets[4]).toMatchObject({ label: "0.8–1.0", countLabel: "52", shadeStep: 4 });
    expect(distribution.buckets[4].ratio).toBeCloseTo(52 / 128, 5);
  });

  it("marks an empty payload as empty", () => {
    const viewModel = mapQualityDashboardToViewModel(emptyDashboard);

    expect(viewModel.isEmpty).toBe(true);
    expect(viewModel.qualityAverageMetric.valueLabel).toBe("—");
    expect(viewModel.distribution.buckets).toHaveLength(0);
    expect(viewModel.distribution.totalLabel).toBe("0 份文档");
  });

  it("flags parse failures with a warning tone", () => {
    const viewModel = mapQualityDashboardToViewModel({
      ...mockQualityDashboard,
      processing: { ...mockQualityDashboard.processing, parse_failed_document_count: 3 },
    });

    expect(viewModel.processingMetrics[0].tone).toBe("warning");
    expect(viewModel.processingMetrics[1].tone).toBeUndefined();
  });
});
