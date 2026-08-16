import { AppShell } from "@/components/layout/app-shell";
import { SystemStatus } from "@/components/system/system-status";
import { RetrievalWorkspace } from "@/features/retrieval";

export default function DashboardPage() {
  return (
    <AppShell title="证据检索" description="在服务端授权范围内定位文档原始片段，不生成模型回答。">
      <RetrievalWorkspace />

      <section className="mt-8 border-t border-[#dce3ec] pt-5" aria-labelledby="system-status-title">
        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(280px,0.45fr)] lg:items-center">
          <div>
            <p className="text-xs font-semibold tracking-[0.12em] text-[#8491a6]">SYSTEM STATUS</p>
            <h2 id="system-status-title" className="mt-2 text-sm font-semibold text-[#42526b]">平台连接状态</h2>
            <p className="mt-1 text-xs leading-5 text-[#8491a6]">仅检查业务 API 可用性；检索服务异常会在搜索结果区域单独提示。</p>
          </div>
          <SystemStatus />
        </div>
      </section>
    </AppShell>
  );
}
