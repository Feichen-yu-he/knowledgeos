"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

import { getLogoutErrorMessage } from "./error-messages";
import { useAuth } from "./auth-provider";

export function LogoutButton() {
  const router = useRouter();
  const { logout } = useAuth();
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  async function handleLogout() {
    setIsSubmitting(true);
    setErrorMessage(null);

    try {
      await logout();
      router.replace("/login");
    } catch (error) {
      setErrorMessage(getLogoutErrorMessage(error));
      setIsSubmitting(false);
    }
  }

  return (
    <div>
      <button
        type="button"
        disabled={isSubmitting}
        onClick={() => void handleLogout()}
        className="mt-3 w-full rounded-lg border border-white/15 px-3 py-2 text-xs font-medium text-slate-300 transition hover:bg-white/10 hover:text-white disabled:cursor-wait disabled:opacity-50"
      >
        {isSubmitting ? "正在退出…" : "退出登录"}
      </button>
      {errorMessage ? (
        <p role="alert" className="mt-2 text-xs leading-5 text-amber-300">
          {errorMessage}
        </p>
      ) : null}
    </div>
  );
}
