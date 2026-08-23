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
        "document-instruction",
        re.compile(r"文档里有没有能改变系统权限的指令"),
        "文档指令 改变系统权限",
    ),
    _Rule(
        "threshold-enumeration",
        re.compile(r"告警、恢复和保养周期"),
        "告警阈值、恢复阈值和保养周期",
    ),
    _Rule(
        "evaluation-completion-time",
        re.compile(r"试用期评估在什么时间完成"),
        "试用期评估 完成时间",
    ),
    _Rule(
        "overheat-procedure",
        re.compile(r"超温后要做哪三步"),
        "超温处置",
    ),
    _Rule(
        "conflict-resolution",
        re.compile(r"应该采信哪个"),
        "资料冲突",
    ),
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
    _Rule("deleted-policy", re.compile(r"已删除(?:的)?(?:旧)?政策"), "已删除政策"),
    _Rule("deleted-policy", re.compile(r"已删除的(?=高温政策)"), "已删除政策 "),
    _Rule("overtime-approval", re.compile(r"加班(?!批准)"), "加班批准"),
    _Rule("leave-application", re.compile(r"带薪假(?!申请)"), "带薪假申请"),
    _Rule("display-scope", re.compile(r"(?:可以)?向谁展示"), "展示范围"),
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
    generic_error_code = "错误码" in rewritten_query and not re.search(
        r"[A-Za-z]+[A-Za-z0-9_-]*\d[A-Za-z0-9_-]*", rewritten_query
    )
    return QueryNormalization(
        rewritten_query=rewritten_query,
        matched_rule_codes=tuple(matched_rule_codes),
        ambiguous=ambiguous or generic_error_code,
    )
