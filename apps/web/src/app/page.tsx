import { AppShell } from "@/components/layout/app-shell";
import { ChatWorkspace } from "@/features/chat";

export default function DashboardPage() {
  return (
    <AppShell
      title="知识助手"
      description="在服务端授权范围内提问，回答流式返回并附来源卡片；无证据或越权时由后端安全拒答。"
    >
      <ChatWorkspace />
    </AppShell>
  );
}
