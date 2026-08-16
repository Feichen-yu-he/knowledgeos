import type { CitationApi } from "./api-types";
import type { CitationViewModel } from "./view-models";

export function mapCitationToViewModel(citation: CitationApi): CitationViewModel {
  const sectionLabel =
    citation.section_path !== null && citation.section_path.length > 0
      ? citation.section_path.join(" / ")
      : "未标注章节";
  const pageLabel = citation.page_number === null ? null : `第 ${citation.page_number} 页`;
  const locationLabel = pageLabel === null ? sectionLabel : `${sectionLabel} · ${pageLabel}`;

  return {
    uiKey: `citation-${citation.evidence_id}`,
    evidenceId: citation.evidence_id,
    sourceLabel: citation.original_filename ?? citation.title ?? "未命名资料",
    versionLabel: `v${citation.document_version}`,
    locationLabel,
    snapshotText: citation.chunk_snapshot,
  };
}
