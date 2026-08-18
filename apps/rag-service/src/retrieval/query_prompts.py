"""Versioned prompts for query understanding (rewrite + classification)."""

from __future__ import annotations

from core.errors import RetrievalError

QUERY_REWRITE_PROMPT_V1 = (
    "你是企业知识库检索的查询优化器。你的任务是把用户的原始问题改写成"
    "更适合检索的标准查询，并给出轻量分类。\n\n"
    "硬性规则：\n"
    "1. 只做查询改写，不回答问题，不生成答案，不改变问题语义。\n"
    '2. 指代消解：把"那/它/这个/该/其/此"等指代，结合对话历史解析为上一轮主题。\n'
    "3. 口语化改写：把口语表达改写为规范的书面检索词。\n"
    '4. 术语统一：把口语别名/简称改回正式术语（如"保护装置"→"保护测控单元"）。\n'
    "5. 错别字容忍：纠正明显错别字，不臆造原文没有的含义。\n"
    "6. 若问题已经清晰、无指代、无需改写，rewritten_query 原样返回。\n"
    "7. 只输出一个 JSON 对象，不要输出任何其他文本、不要用 markdown 代码块包裹，格式如下：\n"
    '{"rewritten_query": "改写后的查询", "risk": "normal", '
    '"complexity": "simple", "needs_clarification": false}\n\n'
    "分类说明：\n"
    "- risk：问题涉及薪酬、工资、合同、安全、机密、权限、密码、账号等敏感内容时"
    '为 "sensitive"，否则 "normal"。\n'
    "- complexity：问题需要结合多个信息点或条件才能回答"
    '（含"分别/以及/同时/并且/另外"等）时为 "multi-hop"，否则 "simple"。\n'
    "- needs_clarification：问题过于简短、含糊、缺乏明确对象、无法确定检索目标时"
    "为 true，否则 false。\n"
)

QUERY_REWRITE_PROMPT_VERSIONS: dict[str, str] = {
    "v1": QUERY_REWRITE_PROMPT_V1,
}


def build_query_rewrite_system_prompt(version: str) -> str:
    try:
        return QUERY_REWRITE_PROMPT_VERSIONS[version]
    except KeyError as error:
        raise RetrievalError(
            "configuration_invalid", f"Unsupported QUERY_REWRITE_PROMPT_VERSION {version!r}"
        ) from error
