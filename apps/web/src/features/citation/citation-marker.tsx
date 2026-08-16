"use client";

export type CitationMarkerProps = {
  evidenceId: string;
  label: string;
};

/**
 * Inline citation marker inside an answer. Clicking it focuses the matching
 * source card in the citation list below the answer.
 */
export function CitationMarker({ evidenceId, label }: CitationMarkerProps) {
  function handleClick() {
    const target = document.getElementById(`citation-${evidenceId}`);
    target?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    target?.focus?.();
  }

  return (
    <button
      type="button"
      onClick={handleClick}
      aria-label={`查看来源 ${label}`}
      className="mx-0.5 inline-flex translate-y-[-0.35em] items-center rounded-md bg-[#edf7f6] px-1.5 py-0.5 align-baseline text-[10px] font-semibold leading-none text-[#08736f] transition hover:bg-[#dceeec] hover:text-[#0d8d88]"
    >
      {label}
    </button>
  );
}
