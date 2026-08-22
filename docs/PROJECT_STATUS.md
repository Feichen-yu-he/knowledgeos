---
document_role: project-status-ssot
authority: authoritative
project: KnowledgeOS
as_of: "2026-08-22T21:00:14+08:00"
authoritative_branch: main
baseline_commit: "3c51c2d1961cc2747bd2dcbadce4383e4380b96f"
owner: project-maintainer
approver: project-maintainer
highest_evidenced_environment: local-dev
production_deployment: not_evidenced
next_review: "2026-08-29"
---

# KnowledgeOS 当前状态与未完成清单（SSOT）

## 1. 阅读与权威规则

本文是 KnowledgeOS **唯一权威当前状态与未完成清单**。只有本文可用于判断能力是否已进入 `main`、是否经过验证、在哪个环境运行，以及还有哪些工作未完成。

[项目上下文](<./KnowledgeOS 项目上下文文档.md>)只提供架构背景；[Sprint 1](<./协作状态.md>)、[Sprint 2](<./协作状态-Sprint2.md>)和 [Sprint 3](<./协作状态-Sprint3.md>)协作状态均为历史快照。设计、计划、演示、评测记录和历史快照不能单独作为当前交付或部署证据。

本文件的事实截止于 `baseline_commit`。晚于该提交的分支工作必须列入“未合并交付”，不能计入 `main` 能力。

## 2. 状态轴

状态必须沿四条独立轴记录，禁止用单一“完成”同时表达设计、合并、验证和部署。

| 状态轴 | 允许值 | 判定规则 |
| --- | --- | --- |
| `design_state` | `proposed` / `approved` / `superseded` | 仅表示方案状态，不证明代码存在 |
| `code_state` | `planned` / `in_progress` / `implemented_unmerged` / `merged_to_main` | `merged_to_main` 必须有完整提交且为权威基线祖先 |
| `verification_state` | `unverified` / `verified_branch` / `verified_main` | 必须记录验证提交、范围、命令或运行证据；分支验证不能替代主分支验证 |
| `deployment_state` | `not_deployed` / `dev` / `staging` / `production` / `production_verified` | 必须绑定环境和部署提交；`production_verified` 还需生产冒烟或监控证据 |

## 3. 当前快照

| 字段 | 当前事实 |
| --- | --- |
| 权威分支 | `main` |
| 权威基线 | `3c51c2d1961cc2747bd2dcbadce4383e4380b96f` |
| 最高有证据环境 | `local-dev` |
| 生产部署 | `not_evidenced`；仓库与现有运行记录均不足以证明生产部署 |
| 已合并重点 | Query Understanding v6；RAG fail-closed 加固；Qdrant 生命周期契约与加固 |
| 未合并重点 | `codex/object-storage-consistency@c924035522f4429205e7d5a6a71fc7c7eb5a3afb` |
| 最高优先级缺口 | v6 冻结评测、Sprint 2/3 评测资产与 runner、CI 强制门禁 |

## 4. 环境矩阵

| 环境 | 提交 | `verification_state` | `deployment_state` | 证据与边界 |
| --- | --- | --- | --- | --- |
| local-dev | `3c51c2d1961cc2747bd2dcbadce4383e4380b96f` | `verified_main` | `dev` | 2026-08-22 本地运行记录：Web HTTP 200、API healthy、RAG healthy、Worker/Relay running、Qdrant 962/962 Point 的 payload 版本一致。这只证明本地运行与所列检查，不证明生产部署或全部业务验收 |
| CI | `3c51c2d1961cc2747bd2dcbadce4383e4380b96f` | `unverified` | `not_deployed` | 现有 [quality workflow](<../.github/workflows/quality.yml>) 配置了基础资产和服务测试，但 v6、Sprint 2/3 冻结资产与强制门禁尚未落地 |
| staging | — | `unverified` | `not_deployed` | 没有可复核部署记录 |
| production | — | `unverified` | `not_deployed` | 没有可复核部署、冒烟或监控记录；[开发基础设施说明](<../infra/README.md>)明确当前 Compose 不具备生产安全控制 |

## 5. 已进入 main 的能力矩阵

| 能力 | `design_state` | `code_state` | `verification_state` | `deployment_state` | main 证据 | 验证边界 |
| --- | --- | --- | --- | --- | --- | --- |
| Sprint 0/1 入库、受权检索、Hybrid RAG、Citation、对话与反馈基线 | `approved` | `merged_to_main` | `unverified` | `dev` | Sprint 0 边界 `7d59f455ef5d4686788036e76c04608dc3218e1a`；Sprint 1 完成 `654e552e50815fc5965f1e2ed88cddc123df14ea`；见 [Sprint 0 收尾快照](<./Sprint0-第一阶段收尾记录.md>)和 [Sprint 1 演示快照](<./Sprint1-第二阶段演示文档.md>) | 历史 dev/E2E 证据未在本文权威基线上完整复验；不外推为生产验证 |
| Query Understanding v6 | `approved` | `merged_to_main` | `unverified` | `dev` | `398061be115518a2f470c2699de0a05f881c6492`；实现见 [query_understanding.py](<../apps/rag-service/src/retrieval/query_understanding.py>)和 [graph.py](<../apps/rag-service/src/answering/graph.py>) | 代码和单测已在基线中；冻结 v6 真实评测仍缺失 |
| RAG fail-closed：reranker 不可用与歧义查询拒绝 | `approved` | `merged_to_main` | `unverified` | `dev` | `c3ea0e32c9112710138a5a37df2486574fc6d36d`、`45a4fb7c971b872a37181d26db861d2526222fb7` | 本地 RAG healthy 不等同于两类故障场景的当前基线复验 |
| Qdrant 生命周期：命名、初始化、校验、重建、切换与回滚加固 | `approved` | `merged_to_main` | `unverified` | `dev` | 截至 `3c51c2d1961cc2747bd2dcbadce4383e4380b96f`；实现见 [qdrant_lifecycle.py](<../apps/data-worker/src/indexing/qdrant_lifecycle.py>)和 [rebuild_collection.py](<../apps/data-worker/src/rebuild_collection.py>) | 本地 Qdrant 962/962 只证明当前集合 payload 版本一致；初始化、重建、切换与回滚未在本文基线上完整复验 |

## 6. 未合并交付

| 交付 | `code_state` | `verification_state` | 与 main 的关系 | 进入当前能力的条件 |
| --- | --- | --- | --- | --- |
| 对象存储一致性 | `implemented_unmerged` | `unverified` | `codex/object-storage-consistency@c924035522f4429205e7d5a6a71fc7c7eb5a3afb`；该提交不是权威基线祖先 | 完成审查并进入 `main`，随后在新的权威基线上复验；在此之前不得写入 main 能力或任何部署结论 |

## 7. 唯一未完成清单

此表是项目 P0–P2 未完成工作的唯一登记处。历史 Sprint 文档中的待办只用于解释其快照，不构成新的当前清单。

| ID | 优先级 | 工作 | 状态 | 完成定义 | 责任 | 依据 |
| --- | --- | --- | --- | --- | --- | --- |
| STATUS-P0-01 | P0 | 冻结 Sprint 3 Query Understanding v6 的 dev、validation、final 评测资产与 fixture 哈希 | `planned` | 资产、schema、manifest、validator 和 runner 可重复执行；final 不参与调参；报告绑定完整 commit 与配置版本 | 主控/E2E | [CI 质量门禁提案](<./evaluation/ci-quality-gates-proposal.md>) |
| STATUS-P0-02 | P0 | 建立 Sprint 2 数据工程评测资产与确定性 runner | `planned` | 覆盖解析、OCR 失败、去重、质量分、Parent-Child 和权限 Metadata；资产冻结且 runner 可在隔离环境复现 | 主控/Data Worker | [CI 质量门禁提案](<./evaluation/ci-quality-gates-proposal.md>) |
| STATUS-P0-03 | P0 | 将 Sprint 2/3 资产校验、确定性回归和 API 零 skip 纳入 CI 强制门禁 | `planned` | PR 与 `main` 的必需检查覆盖 Sprint 0–3；API 集成零 failure、零 error、零 skip；失败不能以跳过替代 | 主控 | [现有 workflow](<../.github/workflows/quality.yml>)、[CI 质量门禁提案](<./evaluation/ci-quality-gates-proposal.md>) |
| STATUS-P1-01 | P1 | 对象存储一致性交付进入 main | `implemented_unmerged` | `c924035522f4429205e7d5a6a71fc7c7eb5a3afb` 所在分支通过审查、合并，并在新 main 基线上完成相关验证 | 主控/API | 分支 `codex/object-storage-consistency` |
| STATUS-P1-02 | P1 | Sprint 3 置信度分级与条件化回答 | `planned` | `evidence_decision` 输出可解释等级；中置信回答明确条件与限制；契约、API、Web 和评测保持一致 | A RAG/主控 | [Sprint 3 历史快照](<./协作状态-Sprint3.md>) |
| STATUS-P1-03 | P1 | 受保护的 v6 真实 validation 与延迟/成本预算 | `planned` | 在指定 commit、冻结资产和完整配置下运行；记录真实或明确标注估算的成本，形成不可变报告和预算基线 | 主控/E2E | [CI 质量门禁提案](<./evaluation/ci-quality-gates-proposal.md>) |
| STATUS-P2-01 | P2 | Claim-Evidence Validation | `planned` | 关键绝对化 Claim 逐条校验 Citation；无证据支撑的结论不作为确定事实输出；回归集覆盖失败路径 | A RAG | [Sprint 3 历史快照](<./协作状态-Sprint3.md>) |
| STATUS-P2-02 | P2 | 高风险问题人工审核路径 | `planned` | 确定存储模型和契约，完成审核标记与只读查询接口，并有权限与审计测试 | B API/主控 | [Sprint 3 历史快照](<./协作状态-Sprint3.md>) |

## 8. 风险与阻塞

| ID | 等级 | 事实 | 控制规则 |
| --- | --- | --- | --- |
| R-01 | 高 | 没有 staging 或 production 部署证据 | 对外表述限定为已合并或本地 dev 验证；只有部署记录和环境验证齐备后才能提升 `deployment_state` |
| R-02 | 高 | v6、Sprint 2/3 的冻结评测与 CI 强制门禁缺失 | STATUS-P0-01 至 STATUS-P0-03 关闭前，不把本地运行健康等同于完整质量门禁 |
| R-03 | 中 | 对象存储一致性仅存在于未合并分支 | 只在“未合并交付”中跟踪，不能关闭 main 能力缺口 |
| R-04 | 中 | 历史文档曾同时维护当前状态并发生漂移 | 旧文档统一降级为非权威快照；所有当前状态和未完成项只更新本文 |

## 9. 证据索引

### 9.1 Git 锚点

| 证据 | 完整提交 | 当前判定 |
| --- | --- | --- |
| Sprint 0 边界 | `7d59f455ef5d4686788036e76c04608dc3218e1a` | 已进入权威基线 |
| Sprint 1 完成 | `654e552e50815fc5965f1e2ed88cddc123df14ea` | 已进入权威基线 |
| Query Understanding v6 | `398061be115518a2f470c2699de0a05f881c6492` | 已进入权威基线 |
| RAG reranker fail-closed | `c3ea0e32c9112710138a5a37df2486574fc6d36d` | 已进入权威基线 |
| RAG ambiguous-query fail-closed | `45a4fb7c971b872a37181d26db861d2526222fb7` | 已进入权威基线 |
| Qdrant 生命周期当前基线 | `3c51c2d1961cc2747bd2dcbadce4383e4380b96f` | `main` 与 `origin/main` 的本文基线 |
| 对象存储一致性分支头 | `c924035522f4429205e7d5a6a71fc7c7eb5a3afb` | 未进入权威基线 |

### 9.2 运行与评测证据

- 2026-08-22 local-dev：Web HTTP 200；API healthy；RAG healthy；Worker/Relay running；Qdrant 962/962 Point 的 payload 版本与目标版本一致。
- [Sprint 0 评测说明](<./evaluation/README.md>)及其 20 条冻结资产当前可通过结构校验。
- [Sprint 1 评测契约](<./evaluation/sprint1-qa.README.md>)及 dev 12、validation 8、final 10 共 30 条资产当前可通过结构校验。
- [CI 质量门禁提案](<./evaluation/ci-quality-gates-proposal.md>)是待落实方案，不是已生效门禁证据。

## 10. 更新责任与证据规则

1. `owner` 负责内容更新，`approver` 负责证据复核；影响能力、契约、迁移、质量门禁或部署状态的变更必须同步更新本文，或在变更说明中明确 `status-impact: none` 及理由。
2. `merged_to_main` 必须提供完整 40 位提交，并证明它是 `baseline_commit` 的祖先。
3. `verified_main` 必须绑定权威基线、验证范围、命令或运行记录和日期；分支测试最高只能记为 `verified_branch`。
4. `dev`、`staging`、`production` 分别记录，进入 `main` 不代表进入任何部署环境。
5. 没有生产部署提交、运行记录和环境验证时，`production_deployment` 必须保持 `not_evidenced`。
6. 未合并分支不能关闭本文的 main 能力或未完成项；合并后还需在新权威基线上复验并更新本文。
7. 所有内部文档链接使用可解析的相对路径；历史文档只保留阶段事实和证据，不再维护滚动当前状态。
8. 每次更新同时修改 `as_of`、`baseline_commit`、相关矩阵和变更记录；超过 `next_review` 未复核时，读者应把易变运行事实视为过期证据。

## 11. 变更记录

| 日期 | 基线 | 变更 |
| --- | --- | --- |
| 2026-08-22 | `3c51c2d1961cc2747bd2dcbadce4383e4380b96f` | 建立唯一项目状态与未完成清单；将历史上下文和 Sprint 状态降级为非权威快照 |
