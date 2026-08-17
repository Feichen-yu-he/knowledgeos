"use client";

import type { QualityDistributionViewModel } from "./view-models";

/**
 * Sequential teal shades for the quality-score bands, light (low score) to dark
 * (high score). The bar width already encodes the count; color only reinforces
 * the score-band position, and every band has a direct text label — identity is
 * never color-alone.
 */
const shadeSteps = ["#dceeec", "#b9dfdc", "#79bbb7", "#3a9a96", "#0d8d88"];

export type QualityDistributionProps = {
  distribution: QualityDistributionViewModel;
};

export function QualityDistribution({ distribution }: QualityDistributionProps) {
  return (
    <section
      aria-labelledby="quality-distribution-title"
      className="rounded-xl border border-[#dce3ec] bg-white p-5 shadow-panel"
    >
      <div className="flex flex-wrap items-end justify-between gap-2">
        <h3 id="quality-distribution-title" className="text-sm font-semibold text-[#16213a]">
          质量分分布
        </h3>
        <span className="text-xs tabular-nums text-[#8491a6]">共 {distribution.totalLabel}</span>
      </div>

      <div className="mt-5 space-y-3" role="list" aria-label="各质量分段文档数">
        {distribution.buckets.map((bucket) => (
          <div key={bucket.uiKey} className="flex items-center gap-3" role="listitem">
            <span className="w-14 shrink-0 text-xs tabular-nums text-[#60708b]">{bucket.label}</span>
            <div
              className="h-2 flex-1 overflow-hidden rounded-full bg-[#eef2f7]"
              role="img"
              aria-label={`质量分 ${bucket.label}：${bucket.countLabel} 份文档`}
            >
              <div
                className="h-full rounded-full"
                style={{ width: `${Math.max(bucket.ratio * 100, bucket.ratio > 0 ? 2 : 0)}%`, backgroundColor: shadeSteps[bucket.shadeStep] }}
              />
            </div>
            <span className="w-12 shrink-0 text-right text-xs font-medium tabular-nums text-[#16213a]">
              {bucket.countLabel}
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}
