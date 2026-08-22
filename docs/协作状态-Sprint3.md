# KnowledgeOS Sprint 3（第四阶段）协作状态

> [!WARNING]
> 本文件是 Sprint 3 历史协作快照，属于**非权威文档**。
> 当前状态、合并边界、环境验证与唯一未完成清单以 [PROJECT_STATUS.md](./PROJECT_STATUS.md) 为准。
> 快照基线起点：2026-08-17，commit `c3761e2`；Sprint 1/2 历史快照见 [协作状态.md](./协作状态.md)、[协作状态-Sprint2.md](./协作状态-Sprint2.md)。
> 阶段定位：RAG Engine 深化——补齐 Query 理解与优化 + 答案可信度控制。

## 1. 契约与迁移基线

| 工件 | 内容 | 状态 |
| --- | --- | --- |
| 迁移 | 本阶段无新迁移（P2-2 人工审核标记如需落库，另行评估） | 无需 |
| `rag-answers-stream.v2` | 现有契约（actor.security_level），P0 沿用 | 冻结 |
| `rag-answers-stream.v3` | 待发：completed 事件加 `confidence`（high/medium/low），P1 需要 | 待 A 窗口提案后主控发 |

## 2. 窗口分工与文件所有权

| 文件/目录 | 主控 | A RAG | B API | C Web |
| --- | --- | --- | --- | --- |
| `apps/rag-service/src/**`、`tests/**` | 读 | **写（本阶段主力）** | 读 | — |
| `apps/api/src/**`（历史/审核标记） | 读 | 读 | **写** | 读 |
| `apps/web/src/**`（置信度展示） | 读 | — | 读 | **写** |
| `docs/**`、`packages/contracts/**` | **写** | 读 | 读 | 读 |

## 3. 工作包与窗口分配

| 工作包 | 内容 | 窗口 |
| --- | --- | --- |
| P0-1 Query Rewrite | 指代消解 + 口语化改写 + 术语统一 + 多轮依赖（LLM 预处理） | A |
| P0-2 Query Classification | 意图/风险分类 → Retrieval Plan | A |
| P0-3 Query Expansion | 同义词/别名扩展（规则优先） | A |
| P1-1 置信度评分 | evidence_decision 输出 confidence（high/medium/low） | A |
| P1-2 条件化回答 | 中置信 → 明确适用条件/限制 | A |
| P2-1 Claim-Evidence Validation | 绝对化措辞逐条验证引用 | A |
| P2-2 人工审核路径 | 高风险问题标记 + 接口 | B |
| Query 理解评测集 | 口语化/指代/术语/多条件样本 | 主控（E2E） |

## 4. 待决策区

| # | 事项 | 提出方 | 建议/选项 | 状态 |
| --- | --- | --- | --- | --- |
| F1 | Query Rewrite 的 LLM 调用策略 | 主控 | 每次请求都 rewrite（+1 调用）vs 仅检测到指代/歧义时才 rewrite | **已定：条件 rewrite**——有历史/指代词（那/它/这个/该/其/此/这）才调 LLM，单轮清晰 query 零额外成本 |
| F2 | confidence 是否进 completed 事件 | 主控 | 进（契约 v3，前端可展示）vs 不进（仅日志） | 建议进，P1 提案 |
| F3 | Query Expansion 术语词典来源 | 主控 | 内置静态词典 vs 知识库元数据提取 vs LLM 生成 | **已定：静态词典**——token 序列→别名序列（6 条机制验证），扩展词只进 keyword OR 组；完整词典由 E2E 评测集驱动补充 |
| F4 | 人工审核标记存储 | 主控 | messages 加 needs_review 标志 vs 独立审核队列表 | 待 B 窗口方案 |

## 5. 集成记录表

| 日期 | 工件/事件 | 说明 | 窗口 | 状态 |
| --- | --- | --- | --- | --- |
| 2026-08-17 | Sprint 3 基线 | 技术方案 `c3761e2` | 主控 | 完成 |
| 2026-08-18 | P0-1..P0-3 Query 理解 | `query_understanding` 节点，commit `398061be115518a2f470c2699de0a05f881c6492` | A | 已合并到 main |
| — | P1-1/P1-2 可信度深化 | 置信度分级 + 条件化回答 | A | 未实施 |
| — | P2-1/P2-2 可信度控制强化 | Claim-Evidence Validation + 人工审核路径 | A/B | 未实施 |
