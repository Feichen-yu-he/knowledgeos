from __future__ import annotations

import pytest

from retrieval.query_normalization import normalize_query


@pytest.mark.parametrize(
    ("query", "anchors", "rule_codes"),
    [
        ("九百型超温线是多少", ("ZX-900", "高温告警阈值"), ("model-zx900", "alarm-threshold")),
        ("ZX 九零零多热会报警", ("ZX-900", "高温告警阈值"), ("model-zx900", "alarm-threshold")),
        ("设备凉到多少能再开", ("恢复运行温度",), ("restart-threshold",)),
        ("ZX9 高温码啥意思", ("ZX9-TEMP-HIGH", "故障含义"), ("error-zx9-temp-high",)),
        ("高温码 ZX9 是什么故障", ("ZX9-TEMP-HIGH", "故障含义"), ("error-zx9-temp-high",)),
    ],
)
def test_normalizes_intent_without_answer_facts(
    query: str, anchors: tuple[str, ...], rule_codes: tuple[str, ...]
) -> None:
    result = normalize_query(query)

    assert all(anchor in result.rewritten_query for anchor in anchors)
    assert result.matched_rule_codes == rule_codes
    assert "散热系统超温" not in result.rewritten_query
    assert "55°C" not in result.rewritten_query
    assert not result.ambiguous


def test_unmatched_query_only_normalizes_whitespace() -> None:
    result = normalize_query("  普通设备   怎么检查  ")

    assert result.rewritten_query == "普通设备 怎么检查"
    assert result.matched_rule_codes == ()
    assert not result.ambiguous


def test_emitted_replacement_is_not_reprocessed() -> None:
    result = normalize_query("复机线")

    assert result.rewritten_query == "恢复运行温度"
    assert result.matched_rule_codes == ("restart-threshold",)


@pytest.mark.parametrize(
    "query",
    [
        "九百型多热会报警",
        "ZX 九零零凉到多少能再开",
        "ZX9 高温码啥意思",
        "普通设备怎么检查",
    ],
)
def test_normalization_is_idempotent(query: str) -> None:
    first = normalize_query(query)
    second = normalize_query(first.rewritten_query)

    assert second.rewritten_query == first.rewritten_query
