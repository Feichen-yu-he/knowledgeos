"""Canonical jieba-based search_text normalization shared by query and ingestion sides.

The data worker must apply :func:`normalize_search_text` to every chunk before it
persists ``document_chunks.search_text``. PostgreSQL derives the tsvector from that
exact string with the ``simple`` config, so the query side must reuse the same token
stream — any divergence between the two sides silently destroys keyword recall.

Algorithm (keep in sync with the worker):
1. Unicode NFKC normalize, then lowercase.
2. Split into maximal CJK runs and non-CJK runs.
3. CJK runs are cut with jieba (default dictionary, HMM enabled).
4. Non-CJK runs are split into ``[a-z0-9]+`` identifier tokens (this implements the
   case normalization and identifier splitting for model numbers, error codes, APIs).
5. Tokens are space-joined; the database ``simple`` config therefore sees exactly one
   lexeme per token.
"""

from __future__ import annotations

import re
import threading
import unicodedata

import jieba

_CJK_BLOCK = r"㐀-䶿一-鿿"
_CJK_PATTERN = re.compile(rf"[{_CJK_BLOCK}]+")
_CJK_OR_NON_CJK_PATTERN = re.compile(rf"([{_CJK_BLOCK}]+)")
_IDENTIFIER_PATTERN = re.compile(r"[a-z0-9]+")
_VALID_TOKEN_PATTERN = re.compile(rf"^[a-z0-9{_CJK_BLOCK}]{{1,64}}$")

# Query-side only: particles and question words that add no discriminating power.
# Never applied on the write side, so it cannot create a write/read token mismatch.
# Deliberately excludes negation words (不/无/未/非/否/没) whose removal would flip
# the meaning of the query.
_QUERY_STOPWORDS = frozenset(
    {
        "的",
        "了",
        "是",
        "在",
        "有",
        "和",
        "与",
        "或",
        "及",
        "并",
        "就",
        "都",
        "也",
        "吗",
        "呢",
        "吧",
        "啊",
        "呀",
        "什么",
        "哪些",
        "哪",
        "哪个",
        "怎么",
        "怎样",
        "如何",
        "为什么",
        "为何",
        "请问",
        "一下",
        "多少",
        "几",
        "我",
        "你",
        "他",
        "它",
        "我们",
        "你们",
        "他们",
        "这",
        "那",
        "中",
        "上",
        "下",
        "里",
        "对",
        "从",
        "向",
        "为",
        "把",
        "被",
        "让",
        "给",
        "请",
        "可以",
        "是否",
        "一个",
    }
)

_jieba_lock = threading.Lock()


def _cut_cjk(segment: str) -> list[str]:
    with _jieba_lock:
        return list(jieba.cut(segment))


def normalize_search_text(text: str) -> str:
    """Return the space-joined canonical token stream for a chunk or a query."""
    normalized = unicodedata.normalize("NFKC", text).lower()
    tokens: list[str] = []
    for segment in _CJK_OR_NON_CJK_PATTERN.split(normalized):
        if not segment:
            continue
        if _CJK_PATTERN.fullmatch(segment):
            tokens.extend(_cut_cjk(segment))
        else:
            tokens.extend(_IDENTIFIER_PATTERN.findall(segment))
    return " ".join(token for token in tokens if _VALID_TOKEN_PATTERN.fullmatch(token))


def build_keyword_tsquery_text(
    query: str, *, max_tokens: int, extra_terms: list[str] | None = None
) -> str | None:
    """Build a ``to_tsquery('simple', ...)`` expression with anchored-OR semantics.

    Identifier tokens (``[a-z0-9]+``, e.g. model numbers and error codes) are
    strong anchors and are AND-ed; every other (CJK) token is OR-ed inside one
    group. A query with only anchors is fully AND-ed; a query with no anchors is
    fully OR-ed.

    ``extra_terms`` are expansion aliases (already normalized) appended to the OR
    group; they must never reach the vector channel. They do not create new
    anchors.

    Tokens come from :func:`normalize_search_text`, which keeps only ``[a-z0-9]``
    and CJK characters — none of which are ``to_tsquery`` operator characters —
    so no additional escaping is required.

    Returns ``None`` when the query carries no discriminative tokens at all, in
    which case the keyword channel must return zero candidates.
    """
    tokens = [
        token for token in normalize_search_text(query).split() if token not in _QUERY_STOPWORDS
    ]
    if not tokens:
        return None
    # Anchors come only from the original query tokens; expansion terms are
    # appended to the OR group so identifier-shaped aliases (e.g. "st330n")
    # never become AND anchors.
    anchors = [token for token in tokens if _IDENTIFIER_PATTERN.fullmatch(token)]
    others = [token for token in tokens if not _IDENTIFIER_PATTERN.fullmatch(token)]
    if extra_terms:
        seen = set(tokens)
        for term in extra_terms:
            for token in normalize_search_text(term).split():
                if token and token not in seen:
                    others.append(token)
                    seen.add(token)
    if len(anchors) + len(others) > max_tokens:
        budget = max_tokens - len(anchors)
        if budget <= 0:
            anchors = anchors[:max_tokens]
            others = []
        else:
            others = others[:budget]
    clauses: list[str] = list(anchors)
    if others:
        clauses.append("(" + " | ".join(others) + ")")
    return " & ".join(clauses)


def warm_tokenization() -> None:
    """Force jieba dictionary initialization before serving traffic."""
    with _jieba_lock:
        jieba.initialize()
    normalize_search_text("KnowledgeOS 分词启动就绪检查。")
