import type { RetrievalSearchRequest, RetrievalSearchResultApi } from "./api-types";
import type { EvidenceResultViewModel } from "./view-models";

export const retrievalQueryMaxLength = 2000;

export function buildRetrievalSearchRequest(query: string, selectedKnowledgeBaseIds: readonly string[]): RetrievalSearchRequest {
  return {
    query: query.trim(),
    knowledge_base_ids: Array.from(new Set(selectedKnowledgeBaseIds)),
  };
}

export function mapRetrievalResultToViewModel(
  result: RetrievalSearchResultApi,
  knowledgeBaseNames: ReadonlyMap<string, string>,
): EvidenceResultViewModel {
  return {
    uiKey: result.chunk_id,
    titleText: result.original_filename,
    contentText: result.content,
    sectionPathLabel: result.section_path.length > 0 ? result.section_path.join(" / ") : "未标注章节",
    pageLabel: result.page_number === null ? "页码未标注" : `第 ${result.page_number} 页`,
    versionLabel: `文档版本 v${result.document_version}`,
    relevanceLabel: result.score.toFixed(3),
    knowledgeBaseLabel: knowledgeBaseNames.get(result.knowledge_base_id) ?? "已授权知识库",
    mimeTypeLabel: result.mime_type,
    technicalLabel: `片段序号 ${result.ordinal} · ${result.embedding_model_version}`,
  };
}
