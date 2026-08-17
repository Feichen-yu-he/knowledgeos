"use client";

import type { MetricCardViewModel, MetricTone } from "./view-models";

const toneClasses: Record<MetricTone, string> = {
  neutral: "border-[#dce3ec] bg-white",
  success: "border-[#b9dfdc] bg-[#f0faf9]",
  warning: "border-[#f3d6ae] bg-[#fffaf3]",
};

export type MetricCardProps = {
  metric: MetricCardViewModel;
};

export function MetricCard({ metric }: MetricCardProps) {
  return (
    <div
      className={`rounded-xl border px-5 py-4 shadow-panel ${toneClasses[metric.tone ?? "neutral"]}`}
      aria-label={`${metric.label}：${metric.valueLabel}`}
    >
      <p className="text-xs font-semibold tracking-[0.08em] text-[#8491a6]">{metric.label}</p>
      <p className="mt-2 text-2xl font-semibold tabular-nums text-[#16213a]">{metric.valueLabel}</p>
      {metric.hint ? <p className="mt-1 text-xs leading-5 text-[#60708b]">{metric.hint}</p> : null}
    </div>
  );
}
