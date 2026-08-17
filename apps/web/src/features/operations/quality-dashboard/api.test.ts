import { describe, expect, it } from "vitest";

import { parseQualityDashboardResponse } from "./api";
import { mockQualityDashboard } from "./mock-data";

describe("parseQualityDashboardResponse", () => {
  it("parses a valid dashboard payload", () => {
    expect(parseQualityDashboardResponse(mockQualityDashboard)).toEqual(mockQualityDashboard);
  });

  it("accepts a null average score", () => {
    expect(
      parseQualityDashboardResponse({
        ...mockQualityDashboard,
        quality: { ...mockQualityDashboard.quality, average_score: null },
      }).quality.average_score,
    ).toBeNull();
  });

  it("rejects a payload missing the processing section", () => {
    const { processing: _processing, ...broken } = mockQualityDashboard;
    expect(() => parseQualityDashboardResponse(broken)).toThrow(
      "Dashboard response does not match the agreed contract",
    );
  });

  it("rejects a negative chunk count", () => {
    expect(() =>
      parseQualityDashboardResponse({
        ...mockQualityDashboard,
        scale: { ...mockQualityDashboard.scale, chunk_count: -1 },
      }),
    ).toThrow("Dashboard response does not match the agreed contract");
  });

  it("rejects an invalid generated_at timestamp", () => {
    expect(() =>
      parseQualityDashboardResponse({ ...mockQualityDashboard, generated_at: "not-a-date" }),
    ).toThrow("Dashboard response does not match the agreed contract");
  });

  it("rejects an average score out of the 0..1 range", () => {
    expect(() =>
      parseQualityDashboardResponse({
        ...mockQualityDashboard,
        quality: { ...mockQualityDashboard.quality, average_score: 1.5 },
      }),
    ).toThrow("Dashboard response does not match the agreed contract");
  });

  it("rejects an inverted bucket band", () => {
    expect(() =>
      parseQualityDashboardResponse({
        ...mockQualityDashboard,
        quality: {
          ...mockQualityDashboard.quality,
          distribution: [{ min: 0.8, max: 0.2, document_count: 3 }],
        },
      }),
    ).toThrow("Dashboard response does not match the agreed contract");
  });
});
