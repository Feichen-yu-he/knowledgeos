from __future__ import annotations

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


def test_tsquery_drops_question_stopwords_but_keeps_meaning() -> None:
    tsquery = build_keyword_tsquery_text("设备有哪些告警功能？", max_tokens=32)
    assert tsquery is not None
    tokens = tsquery.split()
    assert "设备" in tokens
    assert "告警" in tokens
    assert "哪些" not in tokens
    assert "有" not in tokens


def test_tsquery_keeps_negation_words() -> None:
    tsquery = build_keyword_tsquery_text("哪些设备不支持远程访问？", max_tokens=32)
    assert tsquery is not None
    tokens = tsquery.split()
    assert "不" in tokens
    assert "支持" in tokens


def test_stopword_only_query_yields_none() -> None:
    assert build_keyword_tsquery_text("什么？", max_tokens=32) is None


def test_tsquery_respects_token_cap() -> None:
    text = " ".join(f"术语{index}" for index in range(50))
    tsquery = build_keyword_tsquery_text(text, max_tokens=16)
    assert tsquery is not None
    assert len(tsquery.split()) == 16
