from __future__ import annotations

import re

from retrieval.tokenization import build_keyword_tsquery_text, normalize_search_text


def test_chinese_text_is_cut_with_jieba() -> None:
    tokens = normalize_search_text("设备保护测控单元支持越限告警功能").split()
    assert "设备" in tokens
    assert "告警" in tokens
    assert len(tokens) >= 4


def test_identifiers_are_lowercased_and_split() -> None:
    tokens = normalize_search_text("ST330-N 型号 R1.00 版本 E01/23").split()
    assert "st330" in tokens
    assert "n" in tokens
    assert "r1" in tokens
    assert "00" in tokens
    assert "e01" in tokens
    assert "23" in tokens


def test_full_width_and_case_are_normalized() -> None:
    assert normalize_search_text("ＡＢＣ１２３保护") == normalize_search_text("abc123保护")


def test_mixed_cjk_and_identifiers() -> None:
    tokens = normalize_search_text("ST330-N保护测控单元").split()
    assert "st330" in tokens
    assert "n" in tokens
    assert "保护" in tokens


def test_punctuation_is_dropped() -> None:
    assert normalize_search_text("告警，。：；？！（）【】").split() == ["告警"]


def test_normalization_is_deterministic() -> None:
    assert normalize_search_text("设备有哪些告警？") == normalize_search_text("设备有哪些告警？")


def test_tsquery_without_anchors_is_fully_or_joined() -> None:
    assert (
        build_keyword_tsquery_text("设备有哪些告警功能？", max_tokens=32) == "(设备 | 告警 | 功能)"
    )


def test_tsquery_anchors_identifiers_and_ors_the_rest() -> None:
    assert (
        build_keyword_tsquery_text("ST330-N 保护测控单元有哪些告警功能？", max_tokens=32)
        == "st330 & n & (保护 | 测控 | 单元 | 告警 | 功能)"
    )


def test_tsquery_with_only_anchors_is_fully_and_joined() -> None:
    assert build_keyword_tsquery_text("ST330-N E01 23", max_tokens=32) == "st330 & n & e01 & 23"


def test_tsquery_drops_question_stopwords_but_keeps_meaning() -> None:
    tsquery = build_keyword_tsquery_text("设备有哪些告警功能？", max_tokens=32)
    assert tsquery is not None
    assert "哪些" not in tsquery
    assert "有" not in tsquery
    assert "设备" in tsquery
    assert "告警" in tsquery


def test_tsquery_keeps_negation_words() -> None:
    tsquery = build_keyword_tsquery_text("哪些设备不支持远程访问？", max_tokens=32)
    assert tsquery is not None
    assert "不" in tsquery
    assert "支持" in tsquery


def test_tsquery_strips_operator_and_quote_characters() -> None:
    assert (
        build_keyword_tsquery_text('保护 "测控" & | ! 单元', max_tokens=32)
        == "(保护 | 测控 | 单元)"
    )


def test_stopword_only_query_yields_none() -> None:
    assert build_keyword_tsquery_text("什么？", max_tokens=32) is None


def test_tsquery_respects_token_cap() -> None:
    words = ["保护", "测控", "单元", "告警", "功能", "电压", "等级", "场景", "温度", "范围"]
    tsquery = build_keyword_tsquery_text(" ".join(words * 6), max_tokens=16)
    assert tsquery is not None
    extracted = re.findall(r"[^()&|\s]+", tsquery)
    assert len(extracted) == 16


def test_tsquery_appends_extra_terms_to_or_group() -> None:
    tsquery = build_keyword_tsquery_text("告警功能", max_tokens=32, extra_terms=["报警", "预警"])
    assert tsquery is not None
    assert "报警" in tsquery
    assert "预警" in tsquery


def test_tsquery_extra_terms_do_not_create_anchors() -> None:
    tsquery = build_keyword_tsquery_text("保护功能", max_tokens=32, extra_terms=["st330n"])
    assert tsquery is not None
    # st330n is an identifier-shaped token but must stay in the OR group, not an anchor.
    assert tsquery == "(保护 | 功能 | st330n)"


def test_tsquery_extra_terms_are_deduplicated() -> None:
    tsquery = build_keyword_tsquery_text("告警", max_tokens=32, extra_terms=["报警", "告警"])
    assert tsquery == "(告警 | 报警)"
