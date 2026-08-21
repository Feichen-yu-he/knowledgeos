"use client";

import { useEffect, useState } from "react";

import { useAuth } from "@/features/auth";
import { isApiError } from "@/lib/api/client";

import { qualityDashboardApi } from "./api";
import { mapQualityDashboardToViewModel } from "./mappers";
import { MetricCard } from "./metric-card";
import { QualityDistribution } from "./quality-distribution";
import type { QualityDashboardViewModel } from "./view-models";

type DashboardState =
  | { status: "loading" }
  | { status: "ready"; viewModel: QualityDashboardViewModel }
  | { status: "forbidden" }
  | { status: "error"; description: string };

type DashboardRequestState = DashboardState & { requestKey: string };

function isStatus(error: unknown, status: number): boolean {
  return isApiError(error) && error.status === status;
}

function getErrorDescription(error: unknown): string {
  return error instanceof TypeError
    ? "无法连接运营服务，请检查网络后重新加载。"
    : "看板数据暂时不可用，请稍后重新加载。";
}

const repeatedUnauthorizedDescription =
  "登录状态已刷新，但质量看板仍然未授权。请重新登录后重试。";

function AccessDeniedPanel() {
  return (
    <div
      className="rounded-xl border border-dashed border-[#cbd5e1] bg-white px-6 py-12 text-center"
      role="status"
    >
      <span
        className="mx-auto grid h-10 w-10 place-items-center rounded-full bg-[#fff0dc] text-sm font-semibold text-[#b54708]"
        aria-hidden="true"
      >
        !
      </span>
      <h3 className="mt-4 text-base font-semibold text-[#16213a]">暂无查看权限</h3>
      <p className="mx-auto mt-2 max-w-lg text-sm leading-6 text-[#60708b]">
        质量看板仅对管理员开放。如需访问，请联系系统管理员调整角色。
      </p>
    </div>
  );
}

function LoadingDashboard() {
  return (
    <div className="space-y-5" role="status" aria-label="看板加载中">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[0, 1, 2, 3].map((item) => (
          <div
            key={item}
            className="h-28 animate-pulse rounded-xl border border-[#e3e8ef] bg-white p-5"
          >
            <div className="h-3 w-1/3 rounded bg-[#eef2f7]" />
            <div className="mt-4 h-6 w-1/2 rounded bg-[#eef2f7]" />
          </div>
        ))}
      </div>
      <div className="h-56 animate-pulse rounded-xl border border-[#e3e8ef] bg-white p-5">
        <div className="h-3 w-1/4 rounded bg-[#eef2f7]" />
      </div>
    </div>
  );
}

export function QualityDashboardWorkspace() {
  const { session, refreshSession } = useAuth();
  const isAdmin = session?.roles.includes("admin") ?? false;
  const tenantId = session?.tenant.id ?? "anonymous";
  const [requestVersion, setRequestVersion] = useState(0);
  const requestKey = `${tenantId}:${requestVersion}`;
  const [requestState, setRequestState] = useState<DashboardRequestState>(() => ({
    status: "loading",
    requestKey,
  }));
  const state: DashboardState =
    requestState.requestKey === requestKey ? requestState : { status: "loading" };

  useEffect(() => {
    if (!isAdmin) {
      return;
    }

    let active = true;
    const controller = new AbortController();

    void (async () => {
      let refreshedSession = false;

      while (active && !controller.signal.aborted) {
        try {
          const dashboard = await qualityDashboardApi.fetch(controller.signal);
          if (active) {
            setRequestState({
              status: "ready",
              requestKey,
              viewModel: mapQualityDashboardToViewModel(dashboard),
            });
          }
          return;
        } catch (error) {
          if (!active || controller.signal.aborted) {
            return;
          }

          if (isStatus(error, 401)) {
            if (refreshedSession) {
              setRequestState({
                status: "error",
                requestKey,
                description: repeatedUnauthorizedDescription,
              });
              return;
            }

            refreshedSession = true;
            const refreshedAuth = await refreshSession();
            if (
              !active ||
              controller.signal.aborted ||
              refreshedAuth.status !== "authenticated" ||
              !refreshedAuth.session?.roles.includes("admin")
            ) {
              return;
            }
            continue;
          }

          if (isStatus(error, 403)) {
            setRequestState({ status: "forbidden", requestKey });
            return;
          }

          setRequestState({
            status: "error",
            requestKey,
            description: getErrorDescription(error),
          });
          return;
        }
      }
    })();

    return () => {
      active = false;
      controller.abort();
    };
  }, [isAdmin, refreshSession, requestKey]);

  if (!isAdmin || state.status === "forbidden") {
    return <AccessDeniedPanel />;
  }

  if (state.status === "error") {
    return (
      <div
        className="rounded-xl border border-[#f3d6ae] bg-[#fffaf3] px-6 py-12 text-center"
        role="alert"
      >
        <h3 className="text-base font-semibold text-[#16213a]">看板加载失败</h3>
        <p className="mx-auto mt-2 max-w-lg text-sm leading-6 text-[#60708b]">
          {state.description}
        </p>
        <button
          type="button"
          onClick={() => setRequestVersion((version) => version + 1)}
          className="mt-5 rounded-lg bg-[#0d8d88] px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-[#08736f]"
        >
          重新加载
        </button>
      </div>
    );
  }

  if (state.status === "loading") {
    return <LoadingDashboard />;
  }

  const { viewModel } = state;

  if (viewModel.isEmpty) {
    return (
      <div
        className="rounded-xl border border-dashed border-[#cbd5e1] bg-white px-6 py-14 text-center"
        role="status"
      >
        <span
          className="mx-auto grid h-10 w-10 place-items-center rounded-full bg-[#edf7f6] text-lg text-[#08736f]"
          aria-hidden="true"
        >
          ?
        </span>
        <h3 className="mt-4 text-base font-semibold text-[#16213a]">暂无质量数据</h3>
        <p className="mx-auto mt-2 max-w-lg text-sm leading-6 text-[#60708b]">
          数据工程流水线尚未产生可统计的文档。文档入库、评分与去重完成后，将在这里展示数据规模与质量指标。
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex justify-end">
        <button
          type="button"
          onClick={() => setRequestVersion((version) => version + 1)}
          className="rounded-lg border border-[#cbd5e1] px-3 py-1.5 text-xs font-medium text-[#42526b] transition hover:bg-[#f5f7fa]"
        >
          刷新
        </button>
      </div>

      <section aria-labelledby="scale-metrics-title">
        <h2 id="scale-metrics-title" className="mb-3 text-sm font-semibold text-[#16213a]">
          数据规模
        </h2>
        <div className="grid gap-4 sm:grid-cols-2">
          {viewModel.scaleMetrics.map((metric) => (
            <MetricCard key={metric.uiKey} metric={metric} />
          ))}
        </div>
      </section>

      {viewModel.sourceTypeMetrics.length > 0 ? (
        <section aria-labelledby="source-type-metrics-title">
          <h2
            id="source-type-metrics-title"
            className="mb-3 text-sm font-semibold text-[#16213a]"
          >
            来源类型
          </h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {viewModel.sourceTypeMetrics.map((metric) => (
              <MetricCard key={metric.uiKey} metric={metric} />
            ))}
          </div>
        </section>
      ) : null}

      <section aria-labelledby="quality-metrics-title">
        <h2 id="quality-metrics-title" className="mb-3 text-sm font-semibold text-[#16213a]">
          质量概览
        </h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {viewModel.qualityMetrics.map((metric) => (
            <MetricCard key={metric.uiKey} metric={metric} />
          ))}
        </div>
      </section>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.5fr)_minmax(280px,0.5fr)]">
        <QualityDistribution distribution={viewModel.distribution} />

        <section
          aria-labelledby="processing-metrics-title"
          className="rounded-xl border border-[#dce3ec] bg-white p-5 shadow-panel"
        >
          <h3 id="processing-metrics-title" className="text-sm font-semibold text-[#16213a]">
            处理异常
          </h3>
          <div className="mt-4 space-y-3">
            {viewModel.processingMetrics.map((metric) => (
              <MetricCard key={metric.uiKey} metric={metric} />
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
