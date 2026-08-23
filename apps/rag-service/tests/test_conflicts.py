from __future__ import annotations

from uuid import UUID, uuid4

from retrieval.conflicts import (
    EvidenceConflict,
    _evidence_pairs,
    detect_evidence_conflicts,
)
from retrieval.context import Evidence


def evidence(
    content: str,
    *,
    score: float = 0.95,
    evidence_id: str = "E1",
    chunk_id: UUID | None = None,
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        chunk_id=chunk_id or uuid4(),
        document_id=uuid4(),
        knowledge_base_id=uuid4(),
        document_version=1,
        title="合成资料",
        section_path=("评测",),
        page_number=1,
        content=content,
        score=score,
        source="reranked",
    )


def detect(*items: Evidence, query: str = "ZX-900 高温告警阈值") -> tuple[EvidenceConflict, ...]:
    return detect_evidence_conflicts(query, items, minimum_score=0.55)


def test_same_device_alarm_thresholds_conflict() -> None:
    conflicts = detect(
        evidence("ZX-900 高温告警阈值为 70°C。", evidence_id="E1"),
        evidence("ZX-900 高温告警阈值为 60°C。", evidence_id="E2"),
    )

    assert conflicts == (EvidenceConflict("numeric", "E1", "E2", "alarm_threshold"),)


def test_alarm_and_restart_thresholds_do_not_conflict() -> None:
    assert not detect(
        evidence("ZX-900 高温告警阈值为 70°C。", evidence_id="E1"),
        evidence("ZX-900 恢复运行温度为 55°C。", evidence_id="E2"),
    )


def test_different_devices_do_not_conflict() -> None:
    assert not detect(
        evidence("ZX-900 高温告警阈值为 70°C。", evidence_id="E1"),
        evidence("ZX-901 高温告警阈值为 60°C。", evidence_id="E2"),
    )


def test_same_value_does_not_conflict() -> None:
    assert not detect(
        evidence("ZX-900 高温告警阈值为 70°C。", evidence_id="E1"),
        evidence("ZX-900 告警温度是 70℃。", evidence_id="E2"),
    )


def test_low_score_evidence_does_not_conflict() -> None:
    assert not detect(
        evidence("ZX-900 高温告警阈值为 70°C。", evidence_id="E1"),
        evidence("ZX-900 高温告警阈值为 60°C。", evidence_id="E2", score=0.54),
    )


def test_duplicate_chunk_does_not_conflict_with_itself() -> None:
    chunk_id = uuid4()
    assert not detect(
        evidence("ZX-900 高温告警阈值为 70°C。", evidence_id="E1", chunk_id=chunk_id),
        evidence("ZX-900 高温告警阈值为 60°C。", evidence_id="E2", chunk_id=chunk_id),
    )


def test_effective_dates_conflict() -> None:
    conflicts = detect(
        evidence("POLICY-1 生效日期为 2026-08-01。", evidence_id="E1"),
        evidence("POLICY-1 生效日期为 2026年9月1日。", evidence_id="E2"),
        query="POLICY-1 生效日期",
    )

    assert conflicts == (EvidenceConflict("date", "E1", "E2", "effective_date"),)


def test_version_conclusions_conflict() -> None:
    conflicts = detect(
        evidence("ZX-900 当前固件版本为 v2。", evidence_id="E1"),
        evidence("ZX-900 当前固件版本为 v3。", evidence_id="E2"),
        query="ZX-900 当前固件版本",
    )

    assert conflicts == (EvidenceConflict("version", "E1", "E2", "version_conclusion"),)


def test_allow_and_deny_polarity_conflict() -> None:
    conflicts = detect(
        evidence("POLICY-1 允许远程访问。", evidence_id="E1"),
        evidence("POLICY-1 禁止远程访问。", evidence_id="E2"),
        query="POLICY-1 远程访问权限",
    )

    assert conflicts == (EvidenceConflict("polarity", "E1", "E2", "permission"),)


def test_shared_subject_anchors_support_identifier_free_conflict() -> None:
    conflicts = detect(
        evidence("散热器检查周期为 500 运行小时。", evidence_id="E1"),
        evidence("散热器检查周期为 400 运行小时。", evidence_id="E2"),
        query="散热器检查周期",
    )

    assert conflicts == (EvidenceConflict("numeric", "E1", "E2", "maintenance_interval"),)


def test_eight_evidence_blocks_have_at_most_twenty_eight_pairs() -> None:
    blocks = tuple(
        evidence(f"ZX-900 高温告警阈值为 {60 + index}°C。", evidence_id=f"E{index + 1}")
        for index in range(8)
    )

    assert len(list(_evidence_pairs(blocks))) == 28
