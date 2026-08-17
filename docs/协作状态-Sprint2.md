# KnowledgeOS Sprint 2（第三阶段）协作状态

> 本文件是 Sprint 2 多窗口协作的唯一权威状态文件，**仅主控窗口可修改**。
> 基线：2026-08-17（基线 commit `1950023`）。Sprint 1 协作状态见 `docs/协作状态.md`。
> 阶段定位：数据工程——把「能跑」的知识流水线升级为「治理完备」。

## 1. 迁移基线

| 迁移 | 内容 | 状态 |
| --- | --- | --- |
| `20260817_0007` | documents 加 `quality_score`（0..1，可空）+ `fingerprint`（SimHash，char64，可空，带索引）；document_chunks 加 `parent_chunk_id`（uuid 可空，同租户自引用外键 SET NULL，带索引）+ `quality_score`（可空） | **已应用到 dev 库 + knowledgeos_test 库** |

规则：迁移只新增、不修改既有迁移。模型（`apps/api/src/modules/**`）与迁移由主控统一维护。

## 2. 窗口分工与文件所有权

| 文件/目录 | 主控 | D Worker | B API | A RAG | C Web |
| --- | --- | --- | --- | --- | --- |
| `apps/api/src/migrations/**`、`modules/**` | **写** | 读 | 读 | 读 | 读 |
| `apps/data-worker/src/**`、`tests/**` | 读 | **写（第三阶段主力）** | 读 | 读 | — |
| `apps/api/src/api/**`、`services/**`（看板/质量接口） | 读 | 读 | **写** | 读 | 读 |
| `apps/rag-service/src/**`（检索扩展） | 读 | 读 | 读 | **写** | — |
| `apps/web/src/**`、`tests/**` | 读 | — | 读 | — | **写** |
| `docs/**`、`packages/contracts/**` | **写** | 读 | 读 | 读 | 读 |
| `infra/compose/**` | **写（协调）** | 申报后写 | 读 | 申报后写 | 读 |

## 3. 工作包与窗口分配

| 工作包 | 内容 | 窗口 |
| --- | --- | --- |
| P0-1 Excel 数据源 | xlsx/csv 解析 + 表格转语义单元 | D |
| P0-2 扫描 PDF OCR | OCR 接入 + 失败标记 + 低置信隔离 | D |
| P0-3 文档去重 | SimHash 计算 + 入库前去重 | D |
| P0-4 质量评分 | quality_score 计算 + 落库 + 检索排序接入 | D（计算）+ B（落库/接口）+ A（排序） |
| P0-5 Parent-Child Chunk | 父子切片 + 检索扩展父级上下文 | D（切片）+ A（检索） |
| P0-6 质量看板 | 数据规模/处理/质量/检索指标页面 | B（API）+ C（页面） |
| P1-1 PPT 解析 | 幻灯片标题/正文/备注提取 | D |
| P1-2 表格增强 | 复杂/跨页表格结构化 + NL 摘要 | D |
| P1-3 权限 Metadata | security_level 字段 + 检索前过滤（department 留后续） | **已完成**：迁移 0008（documents/users.security_level 0-3）+ 契约 rag-answers-stream v2 + ingestion-job-event v2 + B（上传/actor）+ D（payload）+ A（检索过滤 must_not + 二次校验，v5） |
| P1-4 定期同步 | 文件系统日级同步 + 增量重处理 | D |
| P1-5 双 Collection 重建 | Embedding 升级离线重建 + 别名切换 + 回滚 | D |
| P2-1 治理 Metadata | owner/effective_date/expiry_date 落库 + 展示 | 主控（迁移 0009）+ B |
| P2-2 Git Connector | Git 仓库拉取 → 复用 ingestion 链路 | D |
| P2-3 数据血缘 | 回答→citation→chunk→document 追溯链只读接口 | B |

## 4. 待决策区

| # | 事项 | 提出方 | 建议/选项 | 状态 |
| --- | --- | --- | --- | --- |
| E1 | OCR 引擎选型 | 主控 | RapidOCR（轻量 onnx，~几百 MB）vs PaddleOCR（重，几 GB）vs Tesseract（弱中文）。**当前无扫描件样本**，验证策略：先接引擎 + 失败标记，扫描件质量评测待用户提供样本 | **已裁决**：同意 RapidOCR；依赖暂缓进镜像（懒加载 + `ocr_unavailable` 明确失败），等扫描件样本再评估启用 |
| E2 | 质量评分算法 | 主控 | 文档级 5 维（完整性/可读性/结构性/权威性/新鲜度）加权，输出 0..1；MVP 先用启发式规则，权威性/新鲜度依赖 Metadata 暂用默认 | **已定**：D 窗口实现 0.30/0.30/0.20/0.10/0.10，权威/新鲜默认 0.5，空文档 0 |
| E3 | Parent-Child 检索扩展语义 | 主控 | 子级命中后按 parent_chunk_id 扩展父级上下文，需与 Context Builder 的 token 预算协同；是否进入 RAG Run 统计 | **已定**：A 窗口「统一扩展」——融合后 rerank 结果统一做（父 chunk 只在 PG、两路候选形态一致），双层 token 预算（`parent_context_max_tokens=1200` + `context_max_tokens`）；父扩展不进 RAG Run 统计（可选后续契约 v2 加字段） |
| E4 | SimHash 去重阈值 | 主控 | 汉明距离 ≤3 视为近重复（64-bit SimHash）；MVP 只做文档级，chunk 级去重后续 | **已裁决**：阈值 3→5（D 窗口实测「改一词」距离 5、完全不同 37；5 能抓近重复不误判） |
| E5 | 质量看板指标范围 | 主控 | MVP：数据规模、解析失败率、质量分分布、检索指标；不做实时监控告警 | **已定**：B/C 窗口本轮实现最小闭环（文档/chunk/租户数、平均分、5 桶分布、解析失败、去重命中）；扩展指标（失败率/去重率/向量数/chunk 级质量/检索指标）留后续 |
| E7 | P1-4 同步触发方式 | D 窗口 | sync 检测 vs 自动重处理三选一 | **已裁决：方案 ①**——sync 只检测+报告变更清单（SHA-256 三态），重处理人工走 API（个人项目无调度平台，最务实） |
| E8 | P1-5 别名命名约定 | D 窗口 | 物理 collection v1/v2 + alias current；需 A 窗口 RAG 改用 alias 名 | **已完成**：A 窗口 `qdrant_collection_name` 默认 alias、validator 放宽；ensure_collection 复用（rag-service 无 create 逻辑）；主控建 alias + compose 五处改 alias。**运维提醒**：alias 切 v2 时 EMBEDDING_MODEL_VERSION 须同步改（payload filter 匹配），否则零召回 |
| E9 | data-worker ensure_collection 与 alias 边界 | 主控 | data-worker 的 QdrantIndex.ensure_collection 用 alias 名：alias 存在时 `collection_exists`=True 安全；alias 缺失时会 `create_collection(alias)` 误建物理 collection 叫 current（而非真 alias） | **待 D 窗口评估**（建议：ensure_collection 解析 alias→物理名，或 alias 缺失时先建物理+alias） |
| E10 | Git Connector 落库编排 | D 窗口 | GitConnector 产出 ParsedDocument，但「落库」未接（无 tenant_id/kb_id/object_key）。需：① git_import 命令加 --tenant-id/--knowledge-base-id；② source_object_id 存 chunk metadata_json（不新增列） | **已裁决**：让 D 窗口补 `git_import` 编排命令（source_object_id 存 metadata_json；tenant/kb 由命令参数指定）；git 依赖采纳 Dockerfile 加 git CLI |
| E11 | 治理字段继承 + 血缘 fallback | B 窗口 | ① 版本上传治理字段（owner/effective/expiry）应跨版本继承；② 血缘对已删 chunk 需 fallback 到 chunk_content_snapshot | **已裁决**：两处都补——B 窗口补继承逻辑 + 血缘 fallback；文档 API 暂不纳入 contracts（Sprint 0 API，FastAPI 自动 OpenAPI 够用） |
| E6 | Parent-Child 存量回填方案 | D 窗口 | 存量扁平 chunk 无 parent_chunk_id；方案 A（补父级，现有 chunk_id 不变，citation 安全）/ B（彻底重建，成本高）/ C（不做） | **已完成（方案 A）**：`backfill_parent_chunks.py` content_hash 精确对齐（失败率 0%），286 父 chunk + 689 子有 parent；父 search_text=NULL 不进 keyword；端到端验证父级扩展对存量生效 |

## 5. 集成记录表

| 日期 | 工件/事件 | 说明 | 窗口 | 状态 |
| --- | --- | --- | --- | --- |
| 2026-08-17 | Sprint 2 基线 | 迁移 0007 应用（dev + test 库）、alembic check 全绿、81 tests 全绿 | 主控 | 完成 |
| 2026-08-17 | P0-1..P0-6 数据工程 | D（Excel/OCR/去重/质量分/Parent-Child，101 tests）+ A（检索扩展 + 质量加权 v4，154 tests）+ B（看板 API + 契约，83 tests）+ C（看板页面，162 tests）；端到端验证通过（看板 API 200、RAG v4 链路 200） | D/A/B/C | 完成 |
