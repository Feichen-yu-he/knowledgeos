"""Pure deterministic canonicalization for retrieval queries."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class QueryNormalization:
    rewritten_query: str
    matched_rule_codes: tuple[str, ...]
    ambiguous: bool


@dataclass(frozen=True, slots=True)
class _Rule:
    code: str
    pattern: re.Pattern[str]
    replacement: str


_RULES = (
    _Rule(
        "error-zx9-temp-high",
        re.compile(
            r"(?:ZX9\s*高温(?:故障)?码|高温(?:故障)?码\s*ZX9|那个高温码)",
            re.IGNORECASE,
        ),
        "ZX9-TEMP-HIGH 故障含义",
    ),
    _Rule(
        "restart-threshold",
        re.compile(
            r"(?:冷却恢复线|复机温度(?:要求)?|复机线|凉到多少(?:能再开|可以恢复)|凉到几度才能重启)"
        ),
        "恢复运行温度",
    ),
    _Rule(
        "alarm-threshold",
        re.compile(r"(?:发热到多少会叫|多热会报警|多少度报警|超温线)"),
        "高温告警阈值",
    ),
    _Rule(
        "model-zx900",
        re.compile(r"(?:ZX\s*九零零|九百型)", re.IGNORECASE),
        "ZX-900",
    ),
)


def normalize_query(query: str) -> QueryNormalization:
    """Canonicalize known intent phrases without deriving answer facts.

    Matching reads only the original input.  Inserted replacement text is appended
    directly to the output and therefore cannot trigger another rule.
    """

    parts: list[str] = []
    matched_rule_codes: list[str] = []
    ambiguous = False
    index = 0
    while index < len(query):
        matches = [
            (rule, match)
            for rule in _RULES
            if (match := rule.pattern.match(query, index)) is not None
        ]
        if not matches:
            parts.append(query[index])
            index += 1
            continue
        longest = max(match.end() - match.start() for _, match in matches)
        best = [item for item in matches if item[1].end() - item[1].start() == longest]
        ambiguous = ambiguous or len({rule.replacement for rule, _ in best}) > 1
        rule, match = best[0]
        parts.append(rule.replacement)
        if rule.code not in matched_rule_codes:
            matched_rule_codes.append(rule.code)
        index = match.end()

    rewritten_query = re.sub(r"\s+", " ", "".join(parts)).strip()
    return QueryNormalization(
        rewritten_query=rewritten_query,
        matched_rule_codes=tuple(matched_rule_codes),
        ambiguous=ambiguous,
    )
