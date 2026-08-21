"use client";

import { Fragment, useEffect, type ReactNode } from "react";
import { useRouter } from "next/navigation";

import { AuthLoadingScreen } from "./auth-loading-screen";
import { useAuth } from "./auth-provider";

export type AuthGateProps = {
  children: ReactNode;
};

/**
 * AuthGate is a client-side experience guard only. It is not a security
 * boundary; the backend remains responsible for authentication and every
 * tenant, role, membership, and resource authorization decision.
 */
export function AuthGate({ children }: AuthGateProps) {
  const router = useRouter();
  const { status, errorMessage, refreshSession, sessionRevision } = useAuth();

  useEffect(() => {
    if (status === "unauthenticated") {
      router.replace("/login");
    }
  }, [router, status]);

  if (status === "authenticated") {
    return <Fragment key={sessionRevision}>{children}</Fragment>;
  }

  if (status === "error") {
    return (
      <div className="grid min-h-screen place-items-center bg-[#f5f7fa] px-6">
        <section className="w-full max-w-md rounded-xl border border-[#dce3ec] bg-white p-7 text-center shadow-panel" aria-labelledby="session-error-title">
          <span className="mx-auto grid h-11 w-11 place-items-center rounded-full bg-[#fff4e5] text-lg text-[#b54708]" aria-hidden="true">
            !
          </span>
          <h1 id="session-error-title" className="mt-4 text-lg font-semibold text-[#16213a]">
            无法确认登录状态
          </h1>
          <p className="mt-2 text-sm leading-6 text-[#60708b]">{errorMessage}</p>
          <button
            type="button"
            onClick={() => void refreshSession()}
            className="mt-6 rounded-lg bg-[#0d8d88] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#08736f]"
          >
            重新检查
          </button>
        </section>
      </div>
    );
  }

  return <AuthLoadingScreen message={status === "unauthenticated" ? "正在前往登录页面…" : undefined} />;
}
