import { request } from "@/lib/api/client";

import type { AuthenticatedTenant, AuthenticatedUser, AuthSession, LoginRequest } from "./types";

const invalidAuthContractMessage = "Authentication response does not match the agreed contract";
const sessionRequestTimeoutMs = 10_000;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parseAuthenticatedUser(value: unknown): AuthenticatedUser {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.email !== "string" ||
    typeof value.display_name !== "string"
  ) {
    throw new Error(invalidAuthContractMessage);
  }

  return {
    id: value.id,
    email: value.email,
    display_name: value.display_name,
  };
}

function parseAuthenticatedTenant(value: unknown): AuthenticatedTenant {
  if (!isRecord(value) || typeof value.id !== "string" || typeof value.name !== "string" || typeof value.slug !== "string") {
    throw new Error(invalidAuthContractMessage);
  }

  return {
    id: value.id,
    name: value.name,
    slug: value.slug,
  };
}

export function parseAuthSession(value: unknown): AuthSession {
  if (
    !isRecord(value) ||
    !("user" in value) ||
    !("tenant" in value) ||
    !Array.isArray(value.roles) ||
    !value.roles.every((role) => typeof role === "string")
  ) {
    throw new Error(invalidAuthContractMessage);
  }

  return {
    user: parseAuthenticatedUser(value.user),
    tenant: parseAuthenticatedTenant(value.tenant),
    roles: value.roles,
  };
}

export const authApi = {
  login: async (credentials: LoginRequest): Promise<AuthSession> => {
    const payload = await request<unknown>("/auth/login", {
      method: "POST",
      body: credentials,
    });

    return parseAuthSession(payload);
  },
  logout: () =>
    request<void>("/auth/logout", {
      method: "POST",
    }),
  getCurrentUser: async (): Promise<AuthSession> => {
    const payload = await request<unknown>("/auth/me", {
      method: "GET",
      cache: "no-store",
      signal: AbortSignal.timeout(sessionRequestTimeoutMs),
    });

    return parseAuthSession(payload);
  },
};
