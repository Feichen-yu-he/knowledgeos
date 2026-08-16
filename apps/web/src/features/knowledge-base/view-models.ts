export type KnowledgeBaseListItemViewModel = {
  uiKey: string;
  titleText: string;
  summaryText: string;
  accessLabel: string;
  documentCountLabel: string;
  memberCountLabel: string;
  updatedTimeLabel: string;
};

export type CreateKnowledgeBaseDraftViewModel = {
  titleText: string;
  descriptionText: string;
};

export type CreateKnowledgeBaseFormErrorsViewModel = {
  titleText?: string;
  descriptionText?: string;
};

export type MemberRoleTone = "primary" | "neutral" | "muted";

export type MemberRoleViewModel = {
  uiKey: string;
  avatarText: string;
  displayName: string;
  secondaryText?: string;
  roleLabel: string;
  roleTone?: MemberRoleTone;
};
