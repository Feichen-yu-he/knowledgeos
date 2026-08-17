"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { AuthGate, CurrentUserPanel, useAuth } from "@/features/auth";
import { navigationItems } from "@/lib/navigation";

type AppShellProps = {
  title: string;
  description: string;
  children: ReactNode;
};

export function AppShell({ title, description, children }: AppShellProps) {
  return (
    <AuthGate>
      <AuthenticatedAppShell title={title} description={description}>
        {children}
      </AuthenticatedAppShell>
    </AuthGate>
  );
}

function AuthenticatedAppShell({ title, description, children }: AppShellProps) {
  const pathname = usePathname();
  const { session } = useAuth();
  const isAdmin = session?.roles.includes("admin") ?? false;
  const visibleItems = navigationItems.filter((item) => !item.adminOnly || isAdmin);

  return (
    <div className="min-h-screen bg-[#f5f7fa] lg:grid lg:grid-cols-[256px_1fr]">
      <aside className="flex flex-col bg-[#101a30] px-4 py-5 text-slate-300 lg:fixed lg:inset-y-0 lg:w-64">
        <Link href="/" className="mb-8 flex items-center gap-3 rounded-lg px-3 py-2 text-white">
          <span className="grid h-9 w-9 place-items-center rounded-lg bg-[#0d8d88] text-lg font-bold">K</span>
          <span>
            <strong className="block text-sm tracking-[0.08em]">KNOWLEDGEOS</strong>
            <span className="text-xs text-slate-400">企业知识工作台</span>
          </span>
        </Link>

        <nav aria-label="主导航" className="flex gap-1 overflow-x-auto lg:block lg:space-y-1">
          {visibleItems.map((item) => {
            const active = pathname === item.href;
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`min-w-max rounded-lg px-3 py-3 transition lg:block ${
                  active ? "bg-white/10 text-white" : "text-slate-400 hover:bg-white/5 hover:text-slate-200"
                }`}
              >
                <span className="block text-sm font-medium">{item.label}</span>
                <span className="hidden pt-1 text-xs text-slate-500 lg:block">{item.description}</span>
              </Link>
            );
          })}
        </nav>

        <div className="mt-6 hidden border-t border-white/10 px-3 pt-5 text-xs leading-5 text-slate-500 lg:block">
          Phase 1 · 数据入库闭环
          <br />
          API boundary ready
        </div>

        <CurrentUserPanel />
      </aside>

      <main className="min-w-0 px-5 py-8 sm:px-8 lg:col-start-2 lg:px-12 lg:py-10">
        <header className="mb-9 border-b border-[#dce3ec] pb-6">
          <p className="mb-2 text-xs font-semibold tracking-[0.16em] text-[#0d8d88]">KNOWLEDGEOS / MVP</p>
          <h1 className="text-3xl font-semibold tracking-tight text-[#16213a]">{title}</h1>
          <p className="mt-2 text-sm text-[#60708b]">{description}</p>
        </header>
        {children}
      </main>
    </div>
  );
}
