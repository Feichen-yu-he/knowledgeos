import type { Metadata } from "next";

import { AuthProvider } from "@/features/auth";

import "./globals.css";

export const metadata: Metadata = {
  title: "KnowledgeOS",
  description: "企业知识助手工作台",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN">
      <body>
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
