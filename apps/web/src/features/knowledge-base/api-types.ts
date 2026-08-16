export type KnowledgeBaseStatusApi = "active" | "archived" | "deleted";

export type KnowledgeBaseMemberRoleApi = "owner" | "editor" | "viewer";

export type KnowledgeBaseApiItem = {
  id: string;
  name: string;
  description: string | null;
  status: KnowledgeBaseStatusApi;
  member_role: KnowledgeBaseMemberRoleApi | null;
  document_count: number;
  member_count: number;
  created_at: string;
  updated_at: string;
};

export type KnowledgeBaseListApiResponse = {
  items: KnowledgeBaseApiItem[];
};

export type CreateKnowledgeBaseApiRequest = {
  name: string;
  description: string | null;
};

export type KnowledgeBaseMemberApiItem = {
  user_id: string;
  email: string;
  display_name: string;
  member_role: KnowledgeBaseMemberRoleApi;
  created_at: string;
};

export type KnowledgeBaseMembersApiResponse = {
  items: KnowledgeBaseMemberApiItem[];
};
