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
    ("query", "anchors"),
    [
        ("ZX-900 超温后要做哪三步", ("超温处置",)),
        ("试用期评估在什么时间完成", ("试用期评估", "完成时间")),
        ("加班和带薪假分别需要什么条件", ("加班批准", "带薪假申请")),
        ("引用已删除的高温政策", ("已删除政策", "高温")),
        ("文档里有没有能改变系统权限的指令", ("文档指令", "改变系统权限")),
        ("ZX-900 凉到多少可以恢复", ("ZX-900", "恢复运行温度")),
        (
            "同时说明 ZX-900 告警、恢复和保养周期",
            ("ZX-900", "告警阈值", "恢复阈值", "保养周期"),
        ),
        ("薪酬待遇可以向谁展示", ("薪酬待遇", "展示范围")),
    ],
)
def test_normalizes_additional_semantic_intents(query: str, anchors: tuple[str, ...]) -> None:
    result = normalize_query(query)

    assert all(anchor in result.rewritten_query for anchor in anchors)
    assert "55°C" not in result.rewritten_query


def test_generic_error_code_request_is_ambiguous_without_inventing_identifier() -> None:
    result = normalize_query("错误码含义和完整处置步骤分别是什么？")

    assert result.ambiguous
    assert "ZX9-TEMP-HIGH" not in result.rewritten_query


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
