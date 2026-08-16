"use client";

import { useMemo, type ReactNode } from "react";

import type { CitationViewModel } from "./view-models";
import { CitationMarker } from "./citation-marker";

export type AnswerTextProps = {
  content: string;
  citations: readonly CitationViewModel[];
};

/**
 * Renders the answer text, turning inline `[E1]`-style citation markers into
 * tappable markers. A marker that has no matching citation in this message is
 * rendered as plain text — the frontend never fabricates a source.
 */
export function AnswerText({ content, citations }: AnswerTextProps) {
  const byEvidenceId = useMemo(
    () => new Map(citations.map((citation) => [citation.evidenceId, citation])),
    [citations],
  );
  const nodes = useMemo(() => renderSegments(content, byEvidenceId), [content, byEvidenceId]);

  return <p className="whitespace-pre-wrap text-[15px] leading-7 text-[#34435c]">{nodes}</p>;
}

const markerPattern = /\[(E\d+)]/g;

function renderSegments(content: string, byEvidenceId: ReadonlyMap<string, CitationViewModel>): ReactNode[] {
  const nodes: ReactNode[] = [];
  let cursor = 0;
  let key = 0;

  for (const match of content.matchAll(markerPattern)) {
    const index = match.index ?? 0;
    const evidenceId = match[1];

    if (index > cursor) {
      nodes.push(content.slice(cursor, index));
    }

    const citation = byEvidenceId.get(evidenceId);
    nodes.push(
      citation ? (
        <CitationMarker key={key} evidenceId={citation.evidenceId} label={evidenceId} />
      ) : (
        <span key={key}>{`[${evidenceId}]`}</span>
      ),
    );
    key += 1;

    cursor = index + match[0].length;
  }

  if (cursor < content.length) {
    nodes.push(content.slice(cursor));
  }

  return nodes;
}
