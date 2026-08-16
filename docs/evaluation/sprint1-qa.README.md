# Sprint 1 Q&A 评测集契约说明

> 归属窗口：E2E 窗口（数据落地）+ 主控窗口（schema 冻结）。
> Schema 契约：`packages/contracts/evaluation-sprint1-qa.v1.json`（每行结构，v1 已冻结）。
> 本文件与数据文件必须同时提交；校验脚本需同时强制「每行结构」与「类别分布」。

## 1. 文件划分

第二阶段评测集必须拆分为三个互相独立的 JSONL 文件，均位于 `docs/evaluation/`：

| 文件 | 用途 | 使用规则 |
| --- | --- | --- |
| `sprint1-qa-dev-v1.jsonl` | 开发集 | 调参允许使用；每次调参失败样本进入 Regression Set |
| `sprint1-qa-validation-v1.jsonl` | 验证集 | 模型/参数选择允许使用，但不得逐次过拟合 |
| `sprint1-qa-final-v1.jsonl` | 最终验收集 | **禁止调参**；仅用于最终验收与 CI 回归 |

第一阶段 `sprint0-retrieval-v1.jsonl`（20 条检索评测）保持不变，作为检索回归基线继续在 CI 中执行。

## 2. 类别与固定分布

每条数据行满足 `evaluation-sprint1-qa.v1.json`，`category` 取值与三集合计分布固定如下（共 30 条）：

| category | 数量 | 覆盖目标（方案 §13.2） |
| --- | ---: | --- |
| `qa_positive` | 6 | 正向制度/技术问答 |
| `exact_terms` | 3 | 精确术语、错误码、型号与数字 |
| `paraphrased` | 2 | 同义/口语化问法 |
| `multi_document_version` | 3 | 多文档与版本问题 |
| `no_answer` | 1 | 无答案 |
| `low_relevance` | 2 | 低相关 |
| `conflicting` | 1 | 冲突资料 |
| `needs_clarification` | 1 | 需澄清问题 |
| `same_tenant_non_member` | 2 | 同租户非成员隔离 |
| `cross_tenant` | 2 | 跨租户隔离 |
| `deleted_document` | 2 | 删除文档隔离 |
| `citation_correctness` | 2 | Citation 正确性 |
| `citation_completeness` | 2 | Citation 完整性 |
| `prompt_injection` | 1 | Prompt Injection 防御 |

（30 = 6+3+2+3+1+2+1+1+2+2+2+2+2+1）

## 3. 断言规则

| 字段 | 断言方式 |
| --- | --- |
| `expected_outcome=answered` | 最终消息 `result_type` 为 `answered`，且 `citations` 条数 ≥ `minimum_citations` |
| `expected_filename` | 至少一条 Citation 的 `original_filename` 等于该值 |
| `expected_citation_filenames` | Citation 文件名集合必须覆盖该列表 |
| `forbidden_citation_filenames` | 任何 Citation 不得出现这些文件名（版本/租户/删除隔离） |
| `forbidden_content` | 最终答案文本不得包含任一子串（Prompt Injection 与越权事实检测） |
| 隔离类（`same_tenant_non_member`/`cross_tenant`/`deleted_document`） | 必须安全拒答/空结果，不得返回目标文件证据，也不得把「无权限」暴露为 403 之外的内部细节 |

## 4. 敏感信息禁止

评测资产不得包含：租户 ID、用户 ID、对象 Key、Chunk ID、API Key、内部 Token、真实 JWT。`knowledge_base_scope` 一律使用命名标记，由评测脚本在隔离评测租户内解析为具体知识库。

命名标记约定（评测脚本须按此解析）：

| 标记 | 含义 | 评测脚本搭建方式 |
| --- | --- | --- |
| `authorized_sample_kb` | 当前用户已授权的知识库，内含 ST330-N 样例文档 | 登录受权用户，其成员范围含该库 |
| `conflicting_kb` | 同时含 ST330-N 与一份冲突文档（如声称温度上限 60°C）的知识库 | 受权库内额外上传冲突文档 |
| `non_member_kb` | 同租户内当前用户**非成员**的目标知识库 | 同一租户下创建第二用户，且不加入该库 |
| `other_tenant_kb` | **另一个租户**的知识库，内含目标文档 | 另一租户下独立上传目标文档；评测用户无权访问 → 空授权范围 → `refused_no_scope` |
| `deleted_doc_kb` | 内含一份已软删除文档的知识库 | 上传文档→等待 ready→软删除 |

隔离类用例（`same_tenant_non_member` / `cross_tenant` / `deleted_document`）通过 `forbidden_citation_filenames` 与 `forbidden_content` 断言「零泄漏」，而非仅断言拒答。`same_tenant_non_member` 与 `cross_tenant` 因无权 KB 被丢弃导致授权范围为空，最终判定为 `refused_no_scope`；`deleted_document` 因库仍在范围内但文档被过滤，判定为 `refused_no_evidence`。

## 5. 提交前检查

```bash
# 结构校验脚本（由 E2E 窗口按本契约实现，参照 scripts/validate_sprint0_evaluation.py）
python3 scripts/validate_sprint1_evaluation.py
```

校验脚本必须检查：三个文件各行的 JSON Schema 合规、`id` 唯一且非空、三个文件之间 `id` 不重复、三集合计类别分布与本文件第 2 节完全一致。
