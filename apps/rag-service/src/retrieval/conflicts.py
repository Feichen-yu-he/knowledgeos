"""Pure, bounded conflict detection over citation-eligible evidence."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations
from typing import Literal

from retrieval.context import Evidence
from retrieval.tokenization import normalize_search_text

ConflictKind = Literal["numeric", "date", "version", "polarity"]


@dataclass(frozen=True, slots=True)
class EvidenceConflict:
    kind: ConflictKind
    left_evidence_id: str
    right_evidence_id: str
    attribute_code: str


@dataclass(frozen=True, slots=True)
class _AttributeRule:
    code: str
    aliases: tuple[str, ...]
    kind: ConflictKind


@dataclass(frozen=True, slots=True)
class _Claim:
    rule: _AttributeRule
    value: object
    sentence: str


_ATTRIBUTE_RULES = (
    _AttributeRule(
        "alarm_threshold",
        ("高温告警阈值", "告警温度", "告警阈值"),
        "numeric",
    ),
    _AttributeRule(
        "restart_threshold",
        ("恢复运行温度", "恢复温度", "恢复阈值", "复机温度"),
        "numeric",
    ),
    _AttributeRule(
        "maintenance_interval",
        ("检查周期", "保养周期", "保养频率", "检查频率"),
        "numeric",
    ),
    _AttributeRule("effective_date", ("生效日期", "生效时间"), "date"),
    _AttributeRule("expiry_date", ("失效日期", "到期日期", "截止日期"), "date"),
    _AttributeRule(
        "version_conclusion",
        ("当前固件版本", "固件版本", "当前版本", "适用版本"),
        "version",
    ),
    _AttributeRule("permission", ("远程访问", "访问权限"), "polarity"),
)

_SENTENCE_BOUNDARY = re.compile(r"[。！？!?；;\n]+")
_IDENTIFIER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+)(?![A-Za-z0-9])"
)
_NUMERIC_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*(运行小时|个工作日|小时|天|°\s*[cC]|℃|度)")
_ISO_DATE_PATTERN = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_CHINESE_DATE_PATTERN = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日")
_VERSION_PATTERN = re.compile(
    r"(?:当前固件版本|固件版本|当前版本|适用版本|版本)\s*(?:为|是|:|：)?\s*[vV]?(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)
_DENY_PHRASES = ("不允许", "禁止", "不得", "不可")
_ALLOW_PHRASES = ("允许", "可以", "可")
_SUBJECT_STOPWORDS = frozenset(
    {
        "设备",
        "资料",
        "文档",
        "检查",
        "周期",
        "保养",
        "频率",
        "告警",
        "阈值",
        "温度",
        "恢复",
        "运行",
        "当前",
        "版本",
        "固件",
        "生效",
        "失效",
        "日期",
        "时间",
        "远程",
        "访问",
        "权限",
        "允许",
        "禁止",
    }
)


def detect_evidence_conflicts(
    query: str,
    evidence: tuple[Evidence, ...],
    *,
    minimum_score: float,
) -> tuple[EvidenceConflict, ...]:
    eligible = tuple(item for item in evidence if item.score >= minimum_score)
    conflicts: list[EvidenceConflict] = []
    seen: set[EvidenceConflict] = set()
    for left, right in _evidence_pairs(eligible):
        if left.chunk_id == right.chunk_id or not _same_subject(query, left.content, right.content):
            continue
        left_claims = _extract_claims(left.content)
        right_claims = _extract_claims(right.content)
        for rule in _ATTRIBUTE_RULES:
            left_values = [claim.value for claim in left_claims if claim.rule == rule]
            right_values = [claim.value for claim in right_claims if claim.rule == rule]
            if not left_values or not right_values:
                continue
            if any(
                left_value != right_value
                for left_value in left_values
                for right_value in right_values
            ):
                conflict = EvidenceConflict(
                    rule.kind,
                    left.evidence_id,
                    right.evidence_id,
                    rule.code,
                )
                if conflict not in seen:
                    conflicts.append(conflict)
                    seen.add(conflict)
    return tuple(conflicts)


def _evidence_pairs(
    evidence: tuple[Evidence, ...],
) -> Iterator[tuple[Evidence, Evidence]]:
    return combinations(evidence, 2)


def _extract_claims(content: str) -> tuple[_Claim, ...]:
    claims: list[_Claim] = []
    for sentence in (item.strip() for item in _SENTENCE_BOUNDARY.split(content)):
        if not sentence:
            continue
        for rule in _ATTRIBUTE_RULES:
            if not any(alias in sentence for alias in rule.aliases):
                continue
            value = _extract_value(sentence, rule.kind)
            if value is not None:
                claims.append(_Claim(rule, value, sentence))
    return tuple(claims)


def _extract_value(sentence: str, kind: ConflictKind) -> object | None:
    if kind == "numeric":
        match = _NUMERIC_PATTERN.search(sentence)
        if match is None:
            return None
        number = match.group(1).rstrip("0").rstrip(".")
        unit = match.group(2).replace(" ", "").casefold()
        if unit in {"°c", "℃", "度"}:
            unit = "celsius"
        elif unit in {"运行小时", "小时"}:
            unit = "hours"
        return number, unit
    if kind == "date":
        match = _ISO_DATE_PATTERN.search(sentence) or _CHINESE_DATE_PATTERN.search(sentence)
        return tuple(int(part) for part in match.groups()) if match else None
    if kind == "version":
        match = _VERSION_PATTERN.search(sentence)
        return match.group(1).casefold() if match else None
    if any(phrase in sentence for phrase in _DENY_PHRASES):
        return "deny"
    if any(phrase in sentence for phrase in _ALLOW_PHRASES):
        return "allow"
    return None


def _same_subject(query: str, left: str, right: str) -> bool:
    left_ids = _identifiers(left)
    right_ids = _identifiers(right)
    if left_ids and right_ids:
        return bool(left_ids & right_ids)
    shared = _subject_anchors(query) & _subject_anchors(left) & _subject_anchors(right)
    return bool(shared)


def _identifiers(text: str) -> frozenset[str]:
    return frozenset(match.group(1).casefold() for match in _IDENTIFIER_PATTERN.finditer(text))


def _subject_anchors(text: str) -> frozenset[str]:
    return frozenset(
        token
        for token in normalize_search_text(text).split()
        if len(token) >= 2 and token not in _SUBJECT_STOPWORDS and not token.isdecimal()
    )
