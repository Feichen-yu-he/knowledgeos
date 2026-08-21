import { describe, expect, it } from "vitest";

import { mapQualityDashboardToViewModel } from "./mappers";
import {
  emptyQualityDashboardResponse,
  fastApiQualityDashboardResponse,
  unscoredQualityDashboardResponse,
} from "./test-fixtures";

describe("mapQualityDashboardToViewModel", () => {
  it("maps every frozen dashboard metric", () => {
    const viewModel = mapQualityDashboardToViewModel(fastApiQualityDashboardResponse);

    expect(viewModel.isEmpty).toBe(false);
    expect(viewModel.scaleMetrics.map((metric) => metric.valueLabel)).toEqual(["5", "4"]);
    expect(viewModel.sourceTypeMetrics.map((metric) => [metric.label, metric.valueLabel])).toEqual([
      ["connector", "1"],
      ["upload", "4"],
    ]);
    expect(viewModel.qualityMetrics.map((metric) => [metric.label, metric.valueLabel])).toEqual([
      ["已评分文档数", "3"],
      ["平均质量分", "0.63"],
      ["低质量文档数", "1"],
    ]);
    expect(viewModel.processingMetrics.map((metric) => [metric.label, metric.valueLabel])).toEqual([
      ["失败文档数", "2"],
      ["重复文档数", "1"],
    ]);
  });

  it("uses backend bucket labels, counts and scored-document ratios", () => {
    const { distribution } = mapQualityDashboardToViewModel(fastApiQualityDashboardResponse);

    expect(distribution.totalLabel).toBe("3 份已评分文档");
    expect(distribution.buckets).toHaveLength(4);
    expect(distribution.buckets[0]).toMatchObject({
      label: "0.00-0.25",
      countLabel: "0",
      shadeStep: 0,
    });
    expect(distribution.buckets[3]).toMatchObject({
      label: "0.75-1.00",
      countLabel: "1",
      shadeStep: 3,
    });
    expect(distribution.buckets[3].ratio).toBeCloseTo(1 / 3, 5);
  });

  it("marks an all-zero response as empty", () => {
    const viewModel = mapQualityDashboardToViewModel(emptyQualityDashboardResponse);

    expect(viewModel.isEmpty).toBe(true);
    expect(viewModel.qualityMetrics[1].valueLabel).toBe("暂无评分");
    expect(viewModel.distribution.totalLabel).toBe("0 份已评分文档");
  });

  it("keeps a dashboard with documents but no scores out of the empty state", () => {
    const viewModel = mapQualityDashboardToViewModel(unscoredQualityDashboardResponse);

    expect(viewModel.isEmpty).toBe(false);
    expect(viewModel.qualityMetrics[1].valueLabel).toBe("暂无评分");
    expect(viewModel.distribution.buckets.every((bucket) => bucket.ratio === 0)).toBe(true);
  });
});
