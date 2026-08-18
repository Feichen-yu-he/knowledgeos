"""Static synonym/alias dictionary for rule-first query expansion.

Keys and values are ``normalize_search_text`` token sequences (space-separated
tokens), so they can be matched directly against the normalized query token
stream. Expansion terms are appended to the keyword channel's OR group only —
they never enter the vector channel, to avoid semantic drift.

Decision F3 (dictionary source) is resolved as a built-in static dictionary for
the MVP; richer sources (knowledge-base metadata extraction, LLM generation) are
left to a later stage.
"""

from __future__ import annotations

# token-sequence -> alias token-sequences
SYNONYM_ALIASES: dict[tuple[str, ...], tuple[tuple[str, ...], ...]] = {
    # Model-number variants: query "ST330-N" (st330 n) matches the hyphen-less
    # "ST330N" (st330n) written in documents.
    ("st330", "n"): (("st330n",),),
    # Colloquial "保护装置" -> formal "保护测控单元".
    ("保护", "装置"): (("保护", "测控", "单元"),),
    # Single-token synonyms.
    ("告警",): (("报警",), ("预警",)),
    ("配置",): (("设置",),),
    ("精度",): (("准确度",),),
    ("温度",): (("温升",),),
}


def expand_query_tokens(tokens: list[str]) -> list[str]:
    """Return extra tokens (deduplicated, not already present) for keyword recall.

    Only alias tokens are returned; the caller keeps them out of the vector
    channel. The original tokens are never removed.
    """
    extra: list[str] = []
    seen = set(tokens)
    for key, aliases in SYNONYM_ALIASES.items():
        for start in range(len(tokens) - len(key) + 1):
            if tuple(tokens[start : start + len(key)]) != key:
                continue
            for alias in aliases:
                for token in alias:
                    if token not in seen:
                        extra.append(token)
                        seen.add(token)
    return extra
