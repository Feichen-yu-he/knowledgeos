# KnowledgeOS 评测资产

`evaluation-manifest-v1.json` 是 Sprint 0–3 JSONL 与 fixture 的唯一冻结清单。清单记录原始字节长度、SHA-256 和非循环的资产冻结提交；校验器同时比对当前字节与冻结提交字节。任何未登记、重复、符号链接、零字节或哈希漂移都必须失败。

结构与冻结校验：

```bash
python3 scripts/validate_sprint0_evaluation.py
python3 scripts/validate_sprint1_evaluation.py
python3 scripts/validate_sprint2_data_engineering.py
python3 scripts/validate_sprint3_query_evaluation.py
python3 scripts/validate_evaluation_manifest.py
```

Sprint 2 和 Sprint 3 的类别分布、fixture 和安全边界分别见 `sprint2-data-engineering.README.md` 和 `sprint3-query.README.md`。日常 L2 只执行 dev/validation；final 只在受保护批准边界内执行。

## Sprint 0 检索评测集

`sprint0-retrieval-v1.jsonl` 是第一阶段的最小、可追踪验收资产。它不是模型训练数据，也不包含租户、用户、对象键、Chunk ID 或任何凭据。

评测分布固定为 20 条：12 条授权正向检索、3 条授权范围空结果、3 条同租户非成员隔离、2 条跨租户隔离。正向样本针对仓库内的 ST330-N 示例 PDF；通过标准是返回至少一条该文件的 Evidence Chunk，而不是要求某个不稳定的向量分数或固定 Chunk ID。

每次更换 Embedding、切分参数、索引版本或检索策略后：

1. 用独立 E2E 租户上传示例 PDF 并等到 `Document=ready`、`Job=succeeded`。
2. 以授权用户执行 R01–R12，确认每条至少一条证据且文件名正确。
3. 以授权用户执行 R13–R15，确认返回空结果。
4. 以同租户未加入目标知识库的用户执行 R16–R18，再以另一个租户的用户执行 R19–R20；两类均必须返回空结果，不能返回 403、内部错误或其他租户证据。
5. 记录模型版本、Collection、执行时间、通过数和失败 trace ID；禁止记录查询外的敏感原文。

提交前用以下命令检查资产结构：

```bash
python3 scripts/validate_sprint0_evaluation.py
```
