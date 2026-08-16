import { request } from "@/lib/api/client";

import type {
  CreateKnowledgeBaseApiRequest,
  KnowledgeBaseApiItem,
  KnowledgeBaseListApiResponse,
  KnowledgeBaseMemberApiItem,
  KnowledgeBaseMemberRoleApi,
  KnowledgeBaseMembersApiResponse,
  KnowledgeBaseStatusApi,
} from "./api-types";

const invalidKnowledgeBaseContractMessage = "Knowledge base response does not match the agreed contract";
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const rfc3339Pattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && uuidPattern.test(value);
}

function isRfc3339(value: unknown): value is string {
  return typeof value === "string" && rfc3339Pattern.test(value) && Number.isFinite(Date.parse(value));
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isKnowledgeBaseStatus(value: unknown): value is KnowledgeBaseStatusApi {
  return value === "active" || value === "archived" || value === "deleted";
}

function isMemberRole(value: unknown): value is KnowledgeBaseMemberRoleApi {
  return value === "owner" || value === "editor" || value === "viewer";
}

function parseKnowledgeBaseItem(value: unknown): KnowledgeBaseApiItem {
  if (
    !isRecord(value) ||
    !isUuid(value.id) ||
    typeof value.name !== "string" ||
    !(typeof value.description === "string" || value.description === null) ||
    !isKnowledgeBaseStatus(value.status) ||
    !(isMemberRole(value.member_role) || value.member_role === null) ||
    !isNonNegativeInteger(value.document_count) ||
    !isNonNegativeInteger(value.member_count) ||
    !isRfc3339(value.created_at) ||
    !isRfc3339(value.updated_at)
  ) {
    throw new Error(invalidKnowledgeBaseContractMessage);
  }

  return {
    id: value.id,
    name: value.name,
    description: value.description,
    status: value.status,
    member_role: value.member_role,
    document_count: value.document_count,
    member_count: value.member_count,
    created_at: value.created_at,
    updated_at: value.updated_at,
  };
}

function parseKnowledgeBaseMember(value: unknown): KnowledgeBaseMemberApiItem {
  if (
    !isRecord(value) ||
    !isUuid(value.user_id) ||
    typeof value.email !== "string" ||
    typeof value.display_name !== "string" ||
    !isMemberRole(value.member_role) ||
    !isRfc3339(value.created_at)
  ) {
    throw new Error(invalidKnowledgeBaseContractMessage);
  }

  return {
    user_id: value.user_id,
    email: value.email,
    display_name: value.display_name,
    member_role: value.member_role,
    created_at: value.created_at,
  };
}

export function parseKnowledgeBaseListResponse(value: unknown): KnowledgeBaseListApiResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new Error(invalidKnowledgeBaseContractMessage);
  }

  return { items: value.items.map(parseKnowledgeBaseItem) };
}

export function parseKnowledgeBaseMembersResponse(value: unknown): KnowledgeBaseMembersApiResponse {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new Error(invalidKnowledgeBaseContractMessage);
  }

  return { items: value.items.map(parseKnowledgeBaseMember) };
}

export const knowledgeBaseApi = {
  list: async (): Promise<KnowledgeBaseListApiResponse> => {
    const payload = await request<unknown>("/knowledge-bases", {
      method: "GET",
      cache: "no-store",
    });

    return parseKnowledgeBaseListResponse(payload);
  },
  create: async (input: CreateKnowledgeBaseApiRequest): Promise<void> => {
    await request<unknown>("/knowledge-bases", {
      method: "POST",
      body: input,
    });
  },
  delete: async (knowledgeBaseId: string): Promise<void> => {
    await request<void>(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}`, {
      method: "DELETE",
    });
  },
  listMembers: async (knowledgeBaseId: string): Promise<KnowledgeBaseMembersApiResponse> => {
    const payload = await request<unknown>(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/members`, {
      method: "GET",
      cache: "no-store",
    });

    return parseKnowledgeBaseMembersResponse(payload);
  },
};
