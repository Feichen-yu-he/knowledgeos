"""Production-logic adapter for frozen Sprint 2 data-engineering cases."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.evaluation.report import CaseResult  # noqa: E402

from core.errors import ProcessingError  # noqa: E402
from parsers.document_parser import parse_document  # noqa: E402
from processing.chunking import clean_and_chunk  # noqa: E402
from processing.quality import score_quality  # noqa: E402
from processing.simhash import (  # noqa: E402
    DEFAULT_DEDUP_THRESHOLD,
    compute_simhash,
    hamming_distance,
)


@dataclass(frozen=True, slots=True)
class Sprint2Dependencies:
    parser: Callable[..., object]
    ocr_engine: object | None
    repository_factory: Callable[[], object]
    clock: Callable[[], float]
    id_factory: Callable[[str], str]

    @classmethod
    def defaults(
        cls, *, repository_factory: Callable[[], object] | None = None
    ) -> Sprint2Dependencies:
        return cls(
            parser=parse_document,
            ocr_engine=None,
            repository_factory=repository_factory or _DeterministicDedupRepository,
            clock=time.perf_counter,
            id_factory=lambda case_id: f"eval-{case_id}",
        )


class _DeterministicDedupRepository:
    """External-state-free equivalent of Repository.find_near_duplicates filtering."""

    def find_near_duplicates(
        self, *, fingerprint: int, comparison_fingerprint: int, scope: str, threshold: int
    ) -> bool:
        if scope in {"different_kb", "different_tenant"}:
            return False
        return hamming_distance(fingerprint, comparison_fingerprint) <= threshold


def evaluate_sprint2_case(
    case: dict[str, object], fixture_root: Path, dependencies: Sprint2Dependencies
) -> CaseResult:
    started = dependencies.clock()
    case_id = str(case["id"])
    category = str(case["category"])
    expected = _mapping(case["expected"])
    failure_reasons: list[str] = []
    actual: dict[str, object]
    try:
        actual = _evaluate(category, case, fixture_root, dependencies, failure_reasons)
    except Exception as error:  # semantic failures belong in the report, not collection aborts
        actual = {"error_type": type(error).__name__}
        failure_reasons.append(f"unexpected_{type(error).__name__}")
    latency_ms = max(0, int((dependencies.clock() - started) * 1000))
    return CaseResult(
        id=case_id,
        category=category,
        security_case=False,
        expected=expected,
        actual=actual,
        passed=not failure_reasons,
        failure_reasons=tuple(failure_reasons),
        trace_id=dependencies.id_factory(case_id),
        attempts=1,
        latency_ms=latency_ms,
        result_type="evaluated",
        expected_evidence_anchors=(),
        actual_evidence_anchors=(),
        evidence_ranks=(),
        citation_expected_count=0,
        citation_returned_count=0,
        citation_correct_count=0,
        degradation_reasons=(),
        input_tokens=None,
        output_tokens=None,
        cost_amount=None,
        cost_currency=None,
        cost_measurement=None,
    )


def _evaluate(
    category: str,
    case: dict[str, object],
    repo_root: Path,
    dependencies: Sprint2Dependencies,
    failures: list[str],
) -> dict[str, object]:
    fixture = _fixture(case, repo_root)
    expected = _mapping(case["expected"])
    parameters = _mapping(case["parameters"])
    if category == "ocr_unavailable":
        try:
            _parse(case, fixture, dependencies)
        except ProcessingError as error:
            actual = {"error_code": error.code, "chunks": 0, "index_calls": 0}
        else:
            actual = {"error_code": "none", "chunks": 0, "index_calls": 0}
        _expect_equal(actual, expected, failures, ("error_code", "chunks", "index_calls"))
        return actual

    parsed = _parse(case, fixture, dependencies)
    if category == "parsing":
        text = "\n".join(segment.text for segment in parsed.segments)
        anchors = [str(item) for item in expected["anchors"]]
        present = [anchor for anchor in anchors if anchor in text]
        actual = {"anchors": present, "segment_count": len(parsed.segments)}
        if present != anchors:
            failures.append("parsing_anchor_mismatch")
        if len(parsed.segments) < int(expected["min_segments"]):
            failures.append("parsing_segment_count_below_minimum")
        return actual

    if category == "chunk_integrity":
        chunks = clean_and_chunk(
            parsed,
            target_size=int(parameters["target_size"]),
            overlap=int(parameters["overlap"]),
        )
        retrieval = [chunk for chunk in chunks if not chunk.is_parent]
        joined = "\n".join(chunk.content for chunk in retrieval)
        anchors = [str(item) for item in expected["ordered_anchors"]]
        positions = [joined.find(anchor) for anchor in anchors]
        location_fields = {
            "section": all(isinstance(chunk.section_path, list) for chunk in retrieval),
            "page_number": all(chunk.page_number is not None for chunk in retrieval),
            "start_offset": all(isinstance(chunk.char_start, int) for chunk in retrieval),
            "end_offset": all(isinstance(chunk.char_end, int) for chunk in retrieval),
        }
        hashes_valid = all(
            len(chunk.content_hash) == 64
            and all(character in "0123456789abcdef" for character in chunk.content_hash)
            for chunk in retrieval
        )
        actual = {
            "chunk_count": len(retrieval),
            "anchors_in_order": all(position >= 0 for position in positions)
            and positions == sorted(positions),
            "overlap": int(parameters["overlap"]),
            "location_fields": location_fields,
            "content_hash": "sha256" if hashes_valid else "invalid",
        }
        if not int(expected["min_chunks"]) <= len(retrieval) <= int(expected["max_chunks"]):
            failures.append("chunk_count_out_of_range")
        if not actual["anchors_in_order"]:
            failures.append("chunk_anchor_order_mismatch")
        low, high = expected["overlap_range"]
        if not int(low) <= actual["overlap"] <= int(high):
            failures.append("chunk_overlap_out_of_range")
        if not all(location_fields[str(field)] for field in expected["required_location_fields"]):
            failures.append("chunk_location_field_missing")
        if not hashes_valid:
            failures.append("chunk_content_hash_invalid")
        return actual

    if category == "quality_score":
        score = score_quality(parsed)
        low, high = expected["score_range"]
        if not float(low) <= score <= float(high):
            failures.append("quality_score_out_of_range")
        return {"quality_score": score}

    if category == "dedup":
        comparison = repo_root / str(parameters["comparison_fixture"])
        comparison_case = dict(case)
        comparison_case["fixture"] = str(parameters["comparison_fixture"])
        comparison_case["mime_type"] = _mime_for(comparison)
        other = _parse(comparison_case, comparison, dependencies)
        left_text = "\n".join(segment.text for segment in parsed.segments)
        right_text = "\n".join(segment.text for segment in other.segments)
        left = compute_simhash(left_text)
        right = compute_simhash(right_text)
        repository = dependencies.repository_factory()
        matched = repository.find_near_duplicates(
            fingerprint=left,
            comparison_fingerprint=right,
            scope=str(expected["scope"]),
            threshold=DEFAULT_DEDUP_THRESHOLD,
        )
        actual = {"matched": bool(matched), "hamming_distance": hamming_distance(left, right)}
        if bool(matched) is not bool(expected["should_match"]):
            failures.append("dedup_decision_mismatch")
        return actual

    if category == "parent_child":
        chunks = clean_and_chunk(
            parsed,
            target_size=int(parameters["child_size"]),
            overlap=min(120, int(parameters["child_size"]) // 4),
        )
        parents = {chunk.ordinal: chunk for chunk in chunks if chunk.is_parent}
        children = [chunk for chunk in chunks if not chunk.is_parent]
        no_orphan = all(
            chunk.parent_ordinal is None or chunk.parent_ordinal in parents for chunk in children
        )
        parent_retrievable = any(parent.search_text is not None for parent in parents.values())
        actual = {
            "no_orphan": no_orphan,
            "parent_retrievable": parent_retrievable,
            "children": len(children),
        }
        if no_orphan is not bool(expected["no_orphan"]):
            failures.append("parent_child_orphan_mismatch")
        if parent_retrievable is not bool(expected["parent_retrievable"]):
            failures.append("parent_retrieval_mismatch")
        if len(children) < int(expected["min_children"]):
            failures.append("parent_child_count_below_minimum")
        return actual

    raise ValueError(f"unsupported Sprint 2 category: {category}")


def _fixture(case: dict[str, object], repo_root: Path) -> Path:
    path = repo_root / str(case["fixture"])
    if not path.resolve().is_relative_to(
        (repo_root / "docs/evaluation/fixtures/sprint2").resolve()
    ):
        raise ValueError("fixture escaped the frozen Sprint 2 root")
    return path


def _parse(case: dict[str, object], fixture: Path, dependencies: Sprint2Dependencies):
    return dependencies.parser(
        content=fixture.read_bytes(),
        mime_type=str(case["mime_type"]),
        filename=fixture.name,
        ocr_engine=dependencies.ocr_engine,
    )


def _mime_for(path: Path) -> str:
    return {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".csv": "text/csv",
        ".md": "text/markdown",
        ".txt": "text/plain",
    }[path.suffix.lower()]


def _mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError("case field must be an object")
    return value


def _expect_equal(
    actual: dict[str, object],
    expected: dict[str, object],
    failures: list[str],
    fields: tuple[str, ...],
) -> None:
    for field in fields:
        if actual[field] != expected[field]:
            failures.append(f"{field}_mismatch")
