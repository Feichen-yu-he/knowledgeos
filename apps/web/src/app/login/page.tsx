"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { AuthLoadingScreen, LoginForm, useAuth, type LoginRequest } from "@/features/auth";
import { getLoginErrorMessage } from "@/features/auth/error-messages";

export default function LoginPage() {
  const router = useRouter();
  const { status, login } = useAuth();
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  useEffect(() => {
    if (status === "authenticated") {
      router.replace("/");
    }
  }, [router, status]);

  async function handleLogin(credentials: LoginRequest) {
    setIsSubmitting(true);
    setSubmitError(null);

    try {
      await login(credentials);
      router.replace("/");
    } catch (error) {
      setSubmitError(getLoginErrorMessage(error));
    } finally {
      setIsSubmitting(false);
    }
  }

  if (status === "checking" || status === "authenticated") {
    return <AuthLoadingScreen message={status === "authenticated" ? "正在进入工作台…" : undefined} />;
  }

  const sessionNotice = status === "error" ? "无法确认已有登录状态，你仍可重新登录。" : null;

  return (
    <main className="min-h-screen bg-[#f5f7fa] lg:grid lg:grid-cols-[minmax(320px,0.85fr)_minmax(520px,1.15fr)]">
      <section className="relative overflow-hidden bg-[#101a30] px-7 py-8 text-white sm:px-10 lg:flex lg:min-h-screen lg:flex-col lg:justify-between lg:px-14 lg:py-12">
        <div className="relative z-10">
          <div className="flex items-center gap-3">
            <span className="grid h-10 w-10 place-items-center rounded-lg bg-[#0d8d88] text-lg font-bold">K</span>
            <div>
              <strong className="block text-sm tracking-[0.1em]">KNOWLEDGEOS</strong>
              <span className="text-xs text-slate-400">企业知识工作台</span>
            </div>
          </div>

          <div className="mt-16 max-w-lg lg:mt-28">
            <p className="text-xs font-semibold tracking-[0.18em] text-[#63c5c0]">AUTHORIZED KNOWLEDGE</p>
            <h1 className="mt-5 text-3xl font-semibold leading-tight tracking-tight sm:text-4xl lg:text-5xl">
              让每一次访问，
              <br />
              都从可信身份开始。
            </h1>
            <p className="mt-6 max-w-md text-sm leading-7 text-slate-400">
              登录后进入受控的企业知识空间。资料范围和业务权限始终由后端服务判定。
            </p>
          </div>
        </div>

        <div className="relative z-10 mt-14 grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-2 text-xs text-slate-500 lg:mt-0">
          <span className="h-2 w-2 rounded-full bg-[#0d8d88]" aria-hidden="true" />
          <span>Identity verified by backend</span>
          <span className="h-px w-2 bg-slate-700" aria-hidden="true" />
          <span>HttpOnly Cookie session</span>
        </div>

        <div className="pointer-events-none absolute -bottom-36 -right-28 h-80 w-80 rounded-full border border-white/5" aria-hidden="true" />
        <div className="pointer-events-none absolute -bottom-20 -right-10 h-52 w-52 rounded-full border border-[#0d8d88]/20" aria-hidden="true" />
      </section>

      <section className="grid px-6 py-12 sm:px-10 lg:min-h-screen lg:place-items-center lg:px-16" aria-labelledby="login-title">
        <div className="mx-auto w-full max-w-md">
          <p className="text-xs font-semibold tracking-[0.14em] text-[#0d8d88]">SECURE ACCESS</p>
          <h2 id="login-title" className="mt-3 text-3xl font-semibold tracking-tight text-[#16213a]">
            登录工作台
          </h2>
          <p className="mt-3 text-sm leading-6 text-[#60708b]">使用企业账号继续访问 KnowledgeOS。</p>

          <LoginForm isSubmitting={isSubmitting} errorMessage={submitError ?? sessionNotice} onSubmit={handleLogin} />

          <p className="mt-6 border-t border-[#dce3ec] pt-5 text-xs leading-5 text-[#8491a6]">
            登录状态由服务端安全 Cookie 维护；浏览器不会读取或保存认证令牌。
          </p>
        </div>
      </section>
    </main>
  );
}
