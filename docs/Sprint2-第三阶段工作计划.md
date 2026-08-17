# KnowledgeOS Sprint 2：第三阶段工作计划

> 依据：`第三阶段KnowledgeOS 企业级RAG数据工程架构设计文档.md`（下称「设计文档」）+ 当前项目实际进度。
> 生成时间：2026-08-16，第二阶段（Sprint 1）刚收尾。

## 一、阶段定位与一个关键事实

设计文档定义的第三阶段是「**数据工程**」：把原始企业数据变成可治理、可检索的知识资产。

**关键事实（先厘清，避免重复建设）**：实际开发进度与文档阶段划分存在错位——

- 设计文档「第四阶段 RAG Engine 核心」（Hybrid Retrieval / Reranker / Context / Citation / Evaluation）**已在第二阶段提前完成**。
- 数据工程的**基础流水线**（解析→清洗→切片→Embedding→Qdrant）**在第一、二阶段已经搭起来了**。

因此，第三阶段不是从零建数据工程，而是**在现有 data-worker 流水线上补齐缺口**，把「能跑」升级为「治理完备」。

## 二、现状盘点（已完成 vs 缺失）

### 已具备（Sprint 0/1 已落地）

| 能力 | 现状 |
| --- | --- |
| 数据源 | PDF、DOCX、Markdown、TXT（文件上传） |
| 解析 | 文本提取、标题层级（`section_path`）、页码 |
| 清洗 | 空文档校验、文本标准化（`normalize_search_text`） |
| 切片 | 段落/句子边界切分 + overlap（`target_size`/`overlap`） |
| Metadata | tenant_id、document_id、版本、状态、页码、章节、content_hash |
| Embedding | BGE-M3 + 版本记录 + 向量校验 |
| Vector | Qdrant Payload Filter、软删除、版本化增量更新 |
| 检索质量 | RRF + Reranker + 30 条评测集 + 自动 harness |

### 缺失（对照设计文档 MVP §12 + 增强版 §13）

| # | 缺口 | 设计文档出处 | 优先级 |
| --- | --- | --- | --- |
| 1 | **Excel 解析**（当前仅 PDF/DOCX/MD/TXT） | §12 MVP 明确列 Excel | P0 |
| 2 | **扫描 PDF OCR** + 失败标记 | §12 MVP「扫描 PDF OCR 与失败标记」 | P0 |
| 3 | **内容去重**（文档级哈希已有，缺语义/近重复去重） | §5.2 Deduplication | P0 |
| 4 | **质量评分**（quality_score 全链路缺失） | §5.2 Quality Evaluation | P0 |
| 5 | **Parent-Child Chunk**（父子切片，当前无 `parent_chunk_id`） | §6.3 核心设计 | P0 |
| 6 | **质量看板**（数据规模/处理/质量/检索指标） | §10.3 数据监控 | P0 |
| 7 | PPT 解析 | §4.2 | P1 |
| 8 | 表格提取增强（结构化 + NL 摘要） | §4.2 | P1 |
| 9 | 权限 Metadata（department、authority_level、allowed_roles） | §7.1 安全类 | P1 |
| 10 | 定期同步（文件系统日级） | §10.2 更新机制 | P1 |
| 11 | 双 Collection 索引重建（模型升级切换） | §9.4 | P1 |
| 12 | 治理 Metadata（owner、effective_date、expiry_date） | §7.1 | P2 |
| 13 | 数据库/企业系统 Connector（Confluence/Jira/Git 等） | §13 增强版 | P2 |
| 14 | 数据血缘（chunk→回答的全程追溯） | §13 增强版 | P2 |

> **明确不做（边界）**：Agent 工具调用、知识图谱、SSO/SCIM、大规模实时同步、千万级向量冷热分层——这些是第四/五阶段或企业增强版范畴，设计文档 §13 已划界。

## 三、工作包与实施顺序

### P0 —— MVP 数据工程闭环（补齐设计文档 §12 的 MVP 硬性缺口）

| 工作包 | 内容 | 依赖 |
| --- | --- | --- |
| P0-1 Excel 数据源 | xlsx/csv 解析器 + 表格转语义单元（工作表名、表头、行列语义） | 无 |
| P0-2 扫描 PDF OCR | OCR 引擎接入（如 PaddleOCR/RapidOCR）+ 失败标记 + 低置信隔离 | P0-1 |
| P0-3 文档去重 | content_hash 已有；补语义近重复检测（SimHash/向量相似），保留权威版本 | 无 |
| P0-4 质量评分 | `quality_score` 计算（完整性/可读性/结构性/权威性/新鲜度）+ 落库 + 检索排序接入 | P0-3 |
| P0-5 Parent-Child Chunk | `parent_chunk_id` + 父级（完整章节）/子级（精确检索单元）切片；检索扩展父级上下文 | 无 |
| P0-6 质量看板 | 数据规模、解析失败率、队列积压、Embedding 成功率、质量分、检索指标的运营页面/接口 | P0-4 |

### P1 —— 增强（设计文档 §13 前段，个人项目高价值项）

| 工作包 | 内容 |
| --- | --- |
| P1-1 PPT 解析 | 幻灯片标题/正文/备注提取 |
| P1-2 表格增强 | 跨页表格、复杂 PDF 表格的结构化 + 自然语言摘要 |
| P1-3 权限 Metadata | department/authority_level/allowed_roles 字段 + 检索前权限过滤 |
| P1-4 定期同步 | 文件系统日级同步（变更发现 + 增量重处理） |
| P1-5 双 Collection 重建 | Embedding 模型升级时的离线重建 + 别名切换 + 回滚 |

### P2 —— 企业增强（设计文档 §13，个人项目可选，面试加分项）

| 工作包 | 内容 |
| --- | --- |
| P2-1 治理 Metadata | owner、effective_date、expiry_date |
| P2-2 Connector | 数据库/Git/Confluence 等外部系统连接器 |
| P2-3 数据血缘 | chunk→向量→回答引用的来源追溯链 |

## 四、与已有能力的关系（避免重复建设）

- **检索/问答能力**（Hybrid/Reranker/Context/Citation/Evaluation）已在第二阶段完成，第三阶段**不动**，只在其上游补数据质量。
- **data-worker 是第三阶段的主战场**（`apps/data-worker`），解析/清洗/切片/Metadata 扩展都在这里。
- **Schema 变更**（parent_chunk_id、quality_score、department 等）走主控统一维护的迁移（只新增）。
- 第三阶段完成后，应能回答设计文档 §1 的核心问题：**数据质量决定「能否找到正确资料」**。

## 五、验收标准建议

1. Excel、扫描 PDF 能入库且可检索，失败有明确标记不静默。
2. 重复文档被去重，保留权威版本，可追溯。
3. 每个 Chunk 带 `quality_score` + `parent_chunk_id` + 完整定位 Metadata。
4. 质量看板能展示数据规模、失败率、质量分分布与检索指标。
5. 数据工程评测集覆盖：解析质量、chunk 完整性、去重效果、OCR 失败标记。
6. 全仓测试全绿 + 评测集回归通过。

## 六、建议的启动方式

延续第二阶段的多窗口模式：主控统一维护 schema/契约 + 数据工程评测 schema；D Worker 窗口主导解析/清洗/切片/去重/质量分；质量看板涉及 API（B）+ Web（C）协作。建议先冻结第三阶段的**数据工程评测 schema** 与 **Migration 基线**，再并行开工 P0。
