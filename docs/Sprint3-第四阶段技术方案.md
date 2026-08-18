# KnowledgeOS Sprint 3：第四阶段技术方案（RAG Engine 深化）

> 依据：`第四阶段KnowledgeOS 企业级 RAG Engine 核心架构设计文档.md` + 当前项目进度。
> 生成时间：2026-08-17，第三阶段（数据工程）刚收尾。

## 一、阶段定位与关键事实

第四阶段设计文档定义「RAG Engine 核心」，但**其大部分能力已在第二阶段（Sprint 1）提前完成**——这是一个必须先厘清的事实，避免重复建设：

| 设计文档章节 | 当前状态 |
| --- | --- |
| 四、Retriever 检索（Keyword/Vector/Metadata/权限过滤） | ✅ 已完成（含 security_level 过滤） |
| 五、Hybrid Search（RRF 融合） | ✅ 已完成（锚定 OR + 向量 + RRF） |
| 六、Reranker | ✅ 已完成（候选裁剪 + 降级） |
| 七、Context 构建与 Prompt | ✅ 已完成（Parent-Child 扩展 + Token 预算） |
| 八、System Prompt 原则 | ✅ 已完成 |
| 九、可信度控制（拒答/澄清/Citation 校验） | 🟡 部分（拒答/澄清有，置信度分级无） |
| 十、评估体系 | ✅ 已完成（黄金集 + 自动 harness） |
| **三、Query 理解与优化** | ❌ **完全未做——第四阶段的核心缺口** |

**结论**：第四阶段不是重建 RAG Engine，而是**补齐「Query 理解与优化」模块 + 深化「答案可信度控制」**——即当前系统的两个薄弱环节：用户问题直接进检索（无改写/扩展/拆分），答案无显式置信度分级。

## 二、当前 Pipeline 现状

```
authorize_scope → retrieve_parallel → enrich → fuse → rerank
  → expand_parent → build_context → evidence_decision → generate
```

**薄弱点**：`authorize_scope` 之后、`retrieve_parallel` 之前**没有 Query 理解层**——口语化、多轮指代、术语不一致、复杂多条件的问题，直接以原始文本进检索，导致召回质量依赖用户「问得好」。

## 三、工作包设计

### P0 —— Query 理解与优化（核心缺口）

| 工作包 | 内容 | 实现方式 |
| --- | --- | --- |
| P0-1 Query Rewrite | 指代消解 + 口语化改写 + 术语统一 + 多轮依赖并入历史主题 | LLM 预处理（DeepSeek 轻量改写，一次额外调用） |
| P0-2 Query Classification | 意图/领域/风险分类，输出到 Retrieval Plan | LLM + 规则混合（高风险/歧义用 LLM，其余规则） |
| P0-3 Query Expansion | 同义词/别名/缩写扩展 | 规则优先（复用 normalize_search_text + 术语词典），LLM 兜底 |

**Pipeline 变更**（A 窗口 graph）：
```
authorize_scope → query_understanding（新节点）→ retrieve_parallel → ...
```

`query_understanding` 节点输入：原始 query + 受限历史（已有）+ 授权范围；输出：标准化 query + 意图/风险分类 + 扩展词表。检索器消费标准化 query，`evidence_decision` 消费风险分类（高风险 → 提高拒答阈值）。

### P1 —— 答案可信度深化

| 工作包 | 内容 |
| --- | --- |
| P1-1 置信度评分 | `evidence_decision` 输出显式置信度等级（高/中/低），替代当前二元「answered vs refusal」。等级基于检索相关性 + 证据覆盖度 + Citation 支撑度 + 一致性 + 风险等级 |
| P1-2 条件化回答 | 中置信度 → 条件化回答（明确「适用条件/范围限制」），区别于高置信度的确定回答 |

### P2 —— 可信度控制强化（企业增强）

| 工作包 | 内容 |
| --- | --- |
| P2-1 Claim-Evidence Validation | 关键 Claim（绝对化措辞「所有/必须/一律」）逐条验证引用对应，防止模型扩大原文适用范围（对应设计文档 9.6 失败案例） |
| P2-2 人工审核路径 | 高风险问题（薪酬/合同/安全）标记为需人工审核，落库 + 运营队列（不做完整工作流，MVP 只做标记 + 接口） |

## 四、关键技术决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| Query Rewrite 实现 | **LLM 预处理**（DeepSeek） | 设计文档 3.3 明确「Rewrite 处理指代/口语化/多轮依赖」，规则无法覆盖；一次额外调用 ~1s、成本 ~¥0.001，可接受 |
| Query Expansion 实现 | **规则优先** | 复用 `normalize_search_text`（A/D 共用契约）+ 术语词典；LLM 扩展易过度、不可控，仅在召回不足时兜底 |
| Query Classification | **LLM + 规则混合** | 风险/歧义识别用 LLM（安全关键），常规意图用规则（快、省） |
| 置信度分级 | **服务端规则计算**（非 LLM 主观自信） | 设计文档 9.4 明确「证据充分度而非模型自信」；基于检索相关性 + 覆盖率 + Citation 支撑度，可解释 |
| 多轮依赖 | **LLM rewrite 时并入历史主题** | 当前历史已传 RAG（受限 6 条），rewrite 时把「那/它」解析为上一轮主题，解决 D11 裸代词问题 |

**成本/延迟影响**：Query Rewrite 每次多 1 次 DeepSeek 调用（~1s，~¥0.001），总延迟 26s → ~27s，可接受。Query Expansion 规则零额外成本。

## 五、窗口分工

| 工作包 | 窗口 |
| --- | --- |
| P0-1/2/3 Query 理解节点 + graph 变更 | A RAG |
| P1-1/2 置信度评分 + 条件化回答 | A RAG |
| P2-1 Claim-Evidence Validation | A RAG |
| P2-2 人工审核标记落库 + 接口 | B API |
| Query 理解评测集（口语化/指代/术语/多条件样本） | 主控（E2E） |
| 迁移（如需人工审核标记字段） | 主控 |

**契约影响**：internal answers:stream 的响应需加置信度等级字段（如 `confidence: high/medium/low`）——由 A 窗口提案、主控发 v3；人工审核标记由 B 窗口提契约。

## 六、验收标准

1. 口语化/多轮指代/术语不一致的问题，Query 理解后召回质量提升（评测集 Recall@K 提升，且不伤已有 exact_terms 类召回）。
2. 置信度分级正确：高置信直接回答、中置信条件化、低置信澄清/拒答。
3. 绝对化措辞的 Claim 有对应 Citation，无法支撑的不作为确定事实输出。
4. Query 理解引入后，负向用例（无答案/低相关/越权）仍正确拒答，不因改写/扩展而误召回。
5. 全仓测试全绿 + 评测集回归通过（final 集 10/10 不回归）。

## 七、建议启动方式

先冻结 **Query 理解评测集**（口语化/指代/术语/多条件样本，主控 E2E），再让 A 窗口实现 query_understanding 节点（P0），用评测集验证改写/扩展的召回提升；P1/P2 依赖 P0 的分类输出。建议延续多窗口模式，但本阶段主力在 A 窗口，B/主控做配套。
