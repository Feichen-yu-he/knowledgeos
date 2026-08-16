import type { KnowledgeBaseApiItem, KnowledgeBaseMemberApiItem, KnowledgeBaseMemberRoleApi } from "./api-types";
import type { KnowledgeBaseListItemViewModel, MemberRoleTone, MemberRoleViewModel } from "./view-models";

const roleLabels: Record<KnowledgeBaseMemberRoleApi, string> = {
  owner: "所有者",
  editor: "编辑者",
  viewer: "查看者",
};

const roleTones: Record<KnowledgeBaseMemberRoleApi, MemberRoleTone> = {
  owner: "primary",
  editor: "neutral",
  viewer: "muted",
};

function formatUpdatedTime(value: string): string {
  const formatted = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));

  return `更新于 ${formatted}`;
}

function getKnowledgeBaseAccessLabel(item: KnowledgeBaseApiItem): string {
  const accessLabel = item.member_role ? roleLabels[item.member_role] : "未分配角色";

  if (item.status === "archived") {
    return `${accessLabel} · 已归档`;
  }

  if (item.status === "deleted") {
    return `${accessLabel} · 已删除`;
  }

  return accessLabel;
}

export function mapKnowledgeBaseToListItemViewModel(item: KnowledgeBaseApiItem): KnowledgeBaseListItemViewModel {
  return {
    uiKey: item.id,
    titleText: item.name,
    summaryText: item.description?.trim() || "暂未填写知识库简介。",
    accessLabel: getKnowledgeBaseAccessLabel(item),
    documentCountLabel: `${item.document_count} 份文档`,
    memberCountLabel: `${item.member_count} 位成员`,
    updatedTimeLabel: formatUpdatedTime(item.updated_at),
  };
}

export function mapMemberToRoleViewModel(member: KnowledgeBaseMemberApiItem): MemberRoleViewModel {
  const displayName = member.display_name.trim() || member.email;

  return {
    uiKey: member.user_id,
    avatarText: (displayName.trim() || "U").slice(0, 1).toUpperCase(),
    displayName,
    secondaryText: member.email,
    roleLabel: roleLabels[member.member_role],
    roleTone: roleTones[member.member_role],
  };
}
