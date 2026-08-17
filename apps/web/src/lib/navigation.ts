export type NavigationItem = {
  href: string;
  label: string;
  description: string;
  /** Visible only to users with the admin role (nav is an experience optimization; the backend authorizes). */
  adminOnly?: boolean;
};

export const navigationItems: readonly NavigationItem[] = [
  { href: "/", label: "知识助手", description: "授权范围内流式问答" },
  { href: "/retrieval", label: "证据检索", description: "定位原始片段（调试）" },
  { href: "/knowledge-bases", label: "知识库", description: "知识空间与成员范围" },
  { href: "/documents", label: "文档处理", description: "上传、状态与失败重试" },
  { href: "/operations", label: "质量看板", description: "数据规模与质量指标", adminOnly: true },
];
