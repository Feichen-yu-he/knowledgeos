import { AppShell } from "@/components/layout/app-shell";
import { DocumentWorkspace } from "@/features/documents";

export default function DocumentsPage() {
  return (
    <AppShell title="文档处理" description="资料上传、异步处理状态与失败重试的统一入口。">
      <DocumentWorkspace />
    </AppShell>
  );
}
