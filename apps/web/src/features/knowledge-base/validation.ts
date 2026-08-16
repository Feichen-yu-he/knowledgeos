import type { CreateKnowledgeBaseApiRequest } from "./api-types";
import type { CreateKnowledgeBaseDraftViewModel, CreateKnowledgeBaseFormErrorsViewModel } from "./view-models";

export const knowledgeBaseNameMaxLength = 255;

export function validateCreateKnowledgeBaseDraft(
  value: CreateKnowledgeBaseDraftViewModel,
): CreateKnowledgeBaseFormErrorsViewModel {
  const errors: CreateKnowledgeBaseFormErrorsViewModel = {};
  const trimmedName = value.titleText.trim();

  if (!trimmedName) {
    errors.titleText = "请输入知识库名称。";
  } else if (trimmedName.length > knowledgeBaseNameMaxLength) {
    errors.titleText = `知识库名称不能超过 ${knowledgeBaseNameMaxLength} 个字符。`;
  }

  return errors;
}

export function mapDraftToCreateKnowledgeBaseRequest(
  value: CreateKnowledgeBaseDraftViewModel,
): CreateKnowledgeBaseApiRequest {
  const description = value.descriptionText.trim();

  return {
    name: value.titleText.trim(),
    description: description || null,
  };
}
