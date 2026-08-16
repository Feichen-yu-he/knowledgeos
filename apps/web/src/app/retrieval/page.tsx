import { AppShell } from "@/components/layout/app-shell";
import { RetrievalWorkspace } from "@/features/retrieval";

export default function RetrievalPage() {
  return (
    <AppShell
      title="证据检索"
      description="只读定位授权范围内的原始证据片段，不生成模型回答；供调试、评测与内部联调使用。"
    >
      <RetrievalWorkspace />
    </AppShell>
  );
}
