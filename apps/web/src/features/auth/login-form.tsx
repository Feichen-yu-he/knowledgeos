"use client";

import { type FormEvent } from "react";

import type { LoginRequest } from "./types";

export type LoginFormProps = {
  isSubmitting: boolean;
  errorMessage?: string | null;
  onSubmit: (credentials: LoginRequest) => Promise<void> | void;
};

export function LoginForm({ isSubmitting, errorMessage, onSubmit }: LoginFormProps) {
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    const form = event.currentTarget;
    const formData = new FormData(form);
    const email = String(formData.get("email") ?? "").trim();
    const password = String(formData.get("password") ?? "");

    void Promise.resolve()
      .then(() => onSubmit({ email, password }))
      .catch(() => undefined)
      .finally(() => {
        const passwordInput = form.elements.namedItem("password");
        if (passwordInput instanceof HTMLInputElement) {
          passwordInput.value = "";
        }
      });
  }

  return (
    <form onSubmit={handleSubmit} className="mt-8 space-y-5" aria-describedby={errorMessage ? "login-error" : undefined}>
      <div>
        <label htmlFor="login-email" className="text-sm font-medium text-[#16213a]">
          企业邮箱
        </label>
        <input
          id="login-email"
          name="email"
          type="email"
          autoComplete="email"
          required
          disabled={isSubmitting}
          placeholder="name@company.com"
          className="mt-2 w-full rounded-lg border border-[#cbd5e1] bg-white px-3.5 py-3 text-sm text-[#16213a] placeholder:text-[#94a3b8] disabled:cursor-not-allowed disabled:bg-[#f5f7fa]"
        />
      </div>

      <div>
        <label htmlFor="login-password" className="text-sm font-medium text-[#16213a]">
          密码
        </label>
        <input
          id="login-password"
          name="password"
          type="password"
          autoComplete="current-password"
          required
          disabled={isSubmitting}
          className="mt-2 w-full rounded-lg border border-[#cbd5e1] bg-white px-3.5 py-3 text-sm text-[#16213a] disabled:cursor-not-allowed disabled:bg-[#f5f7fa]"
        />
      </div>

      {errorMessage ? (
        <div id="login-error" role="alert" className="rounded-lg border border-[#f7c7c2] bg-[#fff7f6] px-4 py-3 text-sm leading-6 text-[#912018]">
          {errorMessage}
        </div>
      ) : null}

      <button
        type="submit"
        disabled={isSubmitting}
        className="flex w-full items-center justify-center rounded-lg bg-[#0d8d88] px-4 py-3 text-sm font-semibold text-white transition hover:bg-[#08736f] disabled:cursor-wait disabled:opacity-65"
      >
        {isSubmitting ? "正在登录…" : "登录工作台"}
      </button>
    </form>
  );
}
