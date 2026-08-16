import { AppShell } from "@/components/layout/app-shell";
import { KnowledgeBaseWorkspace } from "@/features/knowledge-base";

export default function KnowledgeBasesPage() {
  return (
    <AppShell title="知识库" description="查看当前账号可访问的知识空间、成员范围与资料概况。">
      <KnowledgeBaseWorkspace />
    </AppShell>
  );
}
