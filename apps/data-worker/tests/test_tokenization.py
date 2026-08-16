"""Lock the write-side search_text tokenization contract.

These tests pin the exact algorithm the ingestion path uses to build
``document_chunks.search_text``. The query side (``apps/rag-service/src/retrieval/tokenization.py``)
applies the identical ``normalize_search_text`` and ANDs the tokens through
``to_tsquery('simple', ...)``, so any drift here silently breaks keyword recall. The
``simple``-config property tests encode the read/write consistency invariant: every token we
emit is a single lexeme under ``to_tsvector('simple', ...)``, and an exact-term query's tokens
are a subset of a matching chunk's tokens.
"""

import re

from processing.tokenization import normalize_search_text, warm_tokenization

_CJK_BLOCK = r"㐀-䶿一-鿿"
_SIMPLE_SAFE_TOKEN = re.compile(rf"^[a-z0-9{_CJK_BLOCK}]{{1,64}}$")


def test_cjk_runs_are_jieba_segmented() -> None:
    tokens = normalize_search_text("企业知识问答平台").split()
    assert "企业" in tokens
    assert "知识" in tokens
    assert "平台" in tokens


def test_english_digits_and_identifiers_are_case_normalized_and_split() -> None:
    assert normalize_search_text("BGE-M3") == "bge m3"
    assert normalize_search_text("ERR-1001") == "err 1001"
    assert normalize_search_text("Model_X100 / v2.1") == "model x100 v2 1"


def test_fullwidth_and_case_are_nfkc_normalized() -> None:
    assert normalize_search_text("ＡＢＣ１２３") == "abc123"


def test_mixed_cjk_and_identifier_text_keeps_both_channels() -> None:
    tokens = normalize_search_text("错误码 ERR-1001 与型号 BGE-M3").split()
    assert tokens == ["错误码", "err", "1001", "与", "型号", "bge", "m3"]


def test_punctuation_only_input_yields_empty_stream() -> None:
    assert normalize_search_text("！！！...，。") == ""
    assert normalize_search_text("") == ""


def test_whitespace_and_punctuation_are_stripped() -> None:
    assert normalize_search_text("  纯标点！！！...，。  ") == "纯 标点"


def test_output_is_deterministic() -> None:
    text = "KnowledgeOS 企业知识问答 ERR-1001"
    assert normalize_search_text(text) == normalize_search_text(text)


def test_every_token_is_single_lexeme_under_simple_config() -> None:
    """Every emitted token must survive the ``simple`` config as exactly one lexeme."""
    samples = [
        "企业知识问答平台",
        "错误码 ERR-1001 与型号 BGE-M3",
        "API-42 / Model_X100 / v2.1",
        "中英文混合 KnowledgeOS 知识库",
        "ＡＢＣ１２３ 全角",
    ]
    for sample in samples:
        tokens = normalize_search_text(sample).split()
        assert tokens, sample
        for token in tokens:
            assert _SIMPLE_SAFE_TOKEN.fullmatch(token), (sample, token)


def test_exact_term_query_is_subset_of_matching_chunk() -> None:
    """Read/write consistency: an exact-term query's tokens must all appear in the chunk."""
    chunk_text = "错误码 ERR-1001 表示数据库连接失败，请重试。"
    query = "ERR-1001"
    chunk_tokens = set(normalize_search_text(chunk_text).split())
    query_tokens = set(normalize_search_text(query).split())
    assert query_tokens <= chunk_tokens


def test_case_mismatched_query_still_matches_chunk() -> None:
    chunk_text = "型号 bge-m3 支持中英双语。"
    query = "BGE-M3"
    assert set(normalize_search_text(query).split()) <= set(
        normalize_search_text(chunk_text).split()
    )


def test_warm_tokenization_initializes_without_error() -> None:
    warm_tokenization()
    assert normalize_search_text("KnowledgeOS 分词启动就绪检查。")
