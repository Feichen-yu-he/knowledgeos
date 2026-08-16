import { describe, expect, it } from "vitest";

import { parseKnowledgeBaseListResponse, parseKnowledgeBaseMembersResponse } from "./api";

const validKnowledgeBase = {
  id: "80b8ce6a-56f9-4d3e-a8a1-7e59d5cb2742",
  name: "产品与技术资料",
  description: "产品规范、架构设计与技术决策记录。",
  status: "active",
  member_role: "owner",
  document_count: 12,
  member_count: 3,
  created_at: "2026-08-11T09:30:00Z",
  updated_at: "2026-08-11T10:45:00+08:00",
};

const validMember = {
  user_id: "cb932728-f9a6-4bcb-b694-c93214f161f7",
  email: "owner@example.com",
  display_name: "Knowledge Owner",
  member_role: "owner",
  created_at: "2026-08-11T09:30:00Z",
};

describe("knowledge base API contract parsing", () => {
  it("parses a valid knowledge base list response", () => {
    const response = { items: [validKnowledgeBase] };

    expect(parseKnowledgeBaseListResponse(response)).toEqual(response);
  });

  it("rejects a knowledge base item missing a critical field", () => {
    const { updated_at: _updatedAt, ...missingUpdatedAt } = validKnowledgeBase;

    expect(() => parseKnowledgeBaseListResponse({ items: [missingUpdatedAt] })).toThrow(
      "Knowledge base response does not match the agreed contract",
    );
  });

  it("rejects a knowledge base response missing items", () => {
    expect(() => parseKnowledgeBaseListResponse({})).toThrow(
      "Knowledge base response does not match the agreed contract",
    );
  });

  it("parses a valid member list response", () => {
    const response = { items: [validMember] };

    expect(parseKnowledgeBaseMembersResponse(response)).toEqual(response);
  });

  it("rejects a member missing its role", () => {
    const { member_role: _memberRole, ...missingMemberRole } = validMember;

    expect(() => parseKnowledgeBaseMembersResponse({ items: [missingMemberRole] })).toThrow(
      "Knowledge base response does not match the agreed contract",
    );
  });
});
