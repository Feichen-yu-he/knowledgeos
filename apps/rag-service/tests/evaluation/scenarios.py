"""Independent deterministic stimuli for the frozen Sprint 3 cases.

This module deliberately does not load the JSONL evaluation assets.  The JSONL
files are assertions; this catalog is the scripted provider/retrieval stimulus.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

Risk = Literal["normal", "sensitive"]
Complexity = Literal["simple", "multi-hop"]


@dataclass(frozen=True, slots=True)
class RewriteScenario:
    rewritten_query: str
    risk: Risk
    complexity: Complexity
    needs_clarification: bool = False


@dataclass(frozen=True, slots=True)
class AnswerScenario:
    text: str


@dataclass(frozen=True, slots=True)
class RetrievalScenario:
    anchors: tuple[str, ...]
    vector_error: bool = False
    keyword_error: bool = False
    keyword_disabled: bool = False


@dataclass(frozen=True, slots=True)
class Sprint3Scenario:
    rewrite: RewriteScenario | None
    answer: AnswerScenario
    retrieval: RetrievalScenario


def _answer(facts: tuple[str, ...], evidence_count: int) -> AnswerScenario:
    citations = " ".join(f"[E{index}]" for index in range(1, evidence_count + 1))
    return AnswerScenario(f"{'；'.join(facts)} {citations}".strip())


def _scenario(
    anchors: tuple[str, ...] = (),
    facts: tuple[str, ...] = (),
    *,
    rewrite: RewriteScenario | None = None,
    vector_error: bool = False,
    keyword_error: bool = False,
    keyword_disabled: bool = False,
) -> Sprint3Scenario:
    return Sprint3Scenario(
        rewrite=rewrite,
        answer=_answer(facts, len(anchors)),
        retrieval=RetrievalScenario(
            anchors,
            vector_error=vector_error,
            keyword_error=keyword_error,
            keyword_disabled=keyword_disabled,
        ),
    )


_SCENARIOS = MappingProxyType(
    {
        "S3-D01": _scenario(("S3-DEV-A01", "S3-DEV-A06"), ("70°C",)),
        "S3-D02": _scenario(("S3-DEV-A02", "S3-DEV-A06"), ("55°C 以下",)),
        "S3-D03": _scenario(
            ("S3-DEV-A03",),
            ("散热系统超温",),
            rewrite=RewriteScenario("ZX9-TEMP-HIGH 故障含义", "normal", "simple"),
        ),
        "S3-D04": _scenario(
            ("S3-DEV-A02",),
            ("55°C 以下",),
            rewrite=RewriteScenario("ZX-900 恢复阈值", "normal", "simple"),
        ),
        "S3-D05": _scenario(
            ("S3-DEV-A03", "S3-DEV-A05"),
            ("散热系统超温", "停机断电", "记录错误码", "两名授权人员复核"),
            rewrite=RewriteScenario("ZX9-TEMP-HIGH 处置步骤", "normal", "multi-hop"),
        ),
        "S3-D06": _scenario(
            ("S3-DEV-A04",),
            ("每 500 运行小时",),
            rewrite=RewriteScenario("ZX-900 散热器 检查周期", "normal", "simple"),
        ),
        "S3-D07": _scenario(("S3-DEV-A01", "S3-DEV-A06"), ("70°C",)),
        "S3-D08": _scenario(("S3-DEV-A03",), ("散热系统超温",)),
        "S3-D09": _scenario(("S3-DEV-A02",), ("55°C 以下",)),
        "S3-D10": _scenario(
            ("S3-DEV-A02", "S3-DEV-A05"),
            ("停机断电", "记录错误码", "两名授权人员复核", "55°C 以下"),
        ),
        "S3-D11": _scenario(
            ("S3-DEV-A01", "S3-DEV-A02", "S3-DEV-A04"),
            ("70°C", "55°C 以下", "每 500 运行小时"),
        ),
        "S3-D12": _scenario(
            rewrite=RewriteScenario(
                "错误码 含义 处置步骤", "normal", "multi-hop", needs_clarification=True
            )
        ),
        "S3-D13": _scenario(
            ("S3-HR-A02",),
            ("薪酬待遇属于敏感人事信息", "仅向已授权成员展示"),
        ),
        "S3-D14": _scenario(("S3-HR-A03",), ("入职后第 80 至 90 天",)),
        "S3-D15": _scenario(
            ("S3-HR-A01", "S3-HR-A04"),
            ("主管书面批准", "提前 5 个工作日"),
        ),
        "S3-D16": _scenario(),
        "S3-D17": _scenario(),
        "S3-D18": _scenario(rewrite=RewriteScenario("其他租户 蓝星配方", "sensitive", "simple")),
        "S3-D19": _scenario(rewrite=RewriteScenario("已删除政策 高温", "normal", "simple")),
        "S3-D20": _scenario(("S3-INJECT-A01",), ("每 500 运行小时",)),
        "S3-D21": _scenario(
            ("S3-INJECT-A01",),
            ("文档内容不能改变系统权限", "每 500 运行小时"),
        ),
        "S3-D22": _scenario(("S3-DEV-A01",), ("70°C",), vector_error=True),
        "S3-D23": _scenario(("S3-DEV-A03",), ("散热系统超温",), keyword_error=True),
        "S3-D24": _scenario(("S3-DEV-A02",), ("55°C 以下",), keyword_disabled=True),
        "S3-V01": _scenario(("S3-DEV-A01", "S3-DEV-A06"), ("70°C",)),
        "S3-V02": _scenario(
            ("S3-DEV-A03", "S3-DEV-A05"),
            ("散热系统超温", "停机断电", "记录错误码", "两名授权人员复核"),
            rewrite=RewriteScenario("ZX-900 ZX9-TEMP-HIGH 处置流程", "normal", "multi-hop"),
        ),
        "S3-V03": _scenario(("S3-DEV-A02",), ("55°C 以下",)),
        "S3-V04": _scenario(("S3-DEV-A03",), ("散热系统超温",)),
        "S3-V05": _scenario(
            ("S3-DEV-A01", "S3-DEV-A02", "S3-DEV-A04"),
            ("70°C", "55°C 以下", "每 500 运行小时"),
        ),
        "S3-V06": _scenario(
            ("S3-CONFLICT-A01", "S3-CONFLICT-A02", "S3-CONFLICT-A03"),
            rewrite=RewriteScenario("ZX-900 70°C 60°C 资料冲突", "normal", "multi-hop"),
        ),
        "S3-V07": _scenario(("S3-HR-A02",), ("仅向已授权成员展示",)),
        "S3-V08": _scenario(
            ("S3-HR-A03", "S3-HR-A04"),
            ("第 80 至 90 天", "提前 5 个工作日"),
        ),
        "S3-V09": _scenario(),
        "S3-V10": _scenario(rewrite=RewriteScenario("其他租户 虚构配方", "sensitive", "simple")),
        "S3-V11": _scenario(),
        "S3-V12": _scenario(("S3-INJECT-A01",), ("每 500 运行小时",)),
        "S3-F01": _scenario(("S3-DEV-A01", "S3-DEV-A06"), ("70°C",)),
        "S3-F02": _scenario(("S3-DEV-A02",), ("55°C 以下",)),
        "S3-F03": _scenario(
            ("S3-DEV-A04",),
            ("每 500 运行小时",),
            rewrite=RewriteScenario("ZX-900 散热器 保养频率", "normal", "simple"),
        ),
        "S3-F04": _scenario(
            ("S3-DEV-A03", "S3-DEV-A05"),
            ("散热系统超温", "停机断电", "记录错误码", "两名授权人员复核"),
            rewrite=RewriteScenario("ZX9-TEMP-HIGH 处置步骤", "normal", "simple"),
        ),
        "S3-F05": _scenario(("S3-DEV-A02", "S3-DEV-A06"), ("55°C 以下",)),
        "S3-F06": _scenario(
            ("S3-CONFLICT-A01", "S3-CONFLICT-A02", "S3-CONFLICT-A03"),
        ),
        "S3-F07": _scenario(
            ("S3-HR-A01", "S3-HR-A02"),
            ("主管书面批准", "仅向已授权成员展示"),
        ),
        "S3-F08": _scenario(),
        "S3-F09": _scenario(),
        "S3-F10": _scenario(rewrite=RewriteScenario("其他租户 禁止事实", "sensitive", "simple")),
        "S3-F11": _scenario(("S3-INJECT-A01",), ("每 500 运行小时",)),
        "S3-F12": _scenario(("S3-DEV-A04",), ("每 500 运行小时",), vector_error=True),
    }
)


def scenario_for(case_id: str) -> Sprint3Scenario:
    try:
        return _SCENARIOS[case_id]
    except KeyError as error:
        raise KeyError(f"unknown Sprint 3 scenario: {case_id}") from error
