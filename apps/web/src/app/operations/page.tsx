import { AppShell } from "@/components/layout/app-shell";
import { QualityDashboardWorkspace } from "@/features/operations/quality-dashboard";

export default function OperationsPage() {
  return (
    <AppShell
      title="质量看板"
      description="数据规模、处理异常与质量分分布的运营视图，仅管理员可见。"
    >
      <QualityDashboardWorkspace />
    </AppShell>
  );
}
