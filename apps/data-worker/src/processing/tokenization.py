"""Write-side jieba search_text normalization, kept in lockstep with the query side.

The query side (``apps/rag-service/src/retrieval/tokenization.py``) applies the identical
:func:`normalize_search_text` to a user query and ANDs the resulting tokens through
``to_tsquery('simple', ...)``. PostgreSQL derives ``document_chunks.search_vector`` from
this exact string with ``to_tsvector('simple', search_text)``, so any divergence between the
two sides silently destroys keyword recall.

Do not change the algorithm here without mirroring the change on the query side.

Algorithm:
1. Unicode NFKC normalize, then lowercase.
2. Split into maximal CJK runs and non-CJK runs.
3. CJK runs are cut with jieba (default dictionary, HMM enabled).
4. Non-CJK runs are split into ``[a-z0-9]+`` identifier tokens (this implements the case
   normalization and identifier splitting for model numbers, error codes, APIs).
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

_jieba_lock = threading.Lock()


def _cut_cjk(segment: str) -> list[str]:
    with _jieba_lock:
        return list(jieba.cut(segment))


def normalize_search_text(text: str) -> str:
    """Return the space-joined canonical token stream for a chunk's ``search_text``."""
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


def warm_tokenization() -> None:
    """Force jieba dictionary initialization before serving traffic."""
    with _jieba_lock:
        jieba.initialize()
    normalize_search_text("KnowledgeOS 分词启动就绪检查。")
