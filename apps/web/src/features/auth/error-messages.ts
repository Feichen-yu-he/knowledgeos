import { isApiError } from "@/lib/api/client";

function isNetworkOrTimeoutError(error: unknown): boolean {
  return (
    error instanceof TypeError ||
    (typeof error === "object" && error !== null && "name" in error && error.name === "TimeoutError")
  );
}

export function getLoginErrorMessage(error: unknown): string {
  if (isApiError(error) && error.status === 401) {
    return "邮箱或密码不正确，请检查后重试。";
  }

  if (isNetworkOrTimeoutError(error)) {
    return "暂时无法连接认证服务，请检查网络后重试。";
  }

  return "登录未完成，请稍后重试。";
}

export function getSessionErrorMessage(error: unknown): string {
  if (isNetworkOrTimeoutError(error)) {
    return "暂时无法连接认证服务，请检查网络后重试。";
  }

  return "暂时无法确认登录状态，请稍后重试。";
}

export function getLogoutErrorMessage(error: unknown): string {
  if (isNetworkOrTimeoutError(error)) {
    return "无法连接认证服务，当前登录状态尚未清除。";
  }

  return "退出登录未完成，请稍后重试。";
}
