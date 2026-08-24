---
document_role: project-status-ssot
authority: integration-candidate
project: KnowledgeOS
as_of: "2026-08-24T10:55:00+08:00"
authoritative_branch: main
authoritative_commit: "3c51c2d1961cc2747bd2dcbadce4383e4380b96f"
integration_candidate_branch: codex/final-enterprise-integration
baseline_commit: "3f46c4f9c44bc1fa13bafdb4f4bc5ce33cdbf44e"
owner: project-maintainer
approver: project-maintainer
highest_evidenced_environment: isolated-integration
production_evidence: absent
next_review: "2026-08-31"
---

# KnowledgeOS 当前状态与未完成清单（SSOT）

## 1. 权威规则

本文是 KnowledgeOS 唯一滚动维护的当前状态与未完成清单。[项目上下文](<./KnowledgeOS 项目上下文文档.md>)只提供架构背景；[Sprint 1](<./协作状态.md>)、[Sprint 2](<./协作状态-Sprint2.md>)和 [Sprint 3](<./协作状态-Sprint3.md>)均为历史快照。

当前文件位于 `codex/final-enterprise-integration`，因此 `authority=integration-candidate`。在该分支进入 `main` 并基于合并结果复验前：

- `main@3c51c2d1961cc2747bd2dcbadce4383e4380b96f` 仍是权威代码基线；
- `baseline_commit=3f46c4f9c44bc1fa13bafdb4f4bc5ce33cdbf44e` 只证明集成候选的分支状态；
- 分支验证最高只能记为 `verified_branch`，不能写成 `verified_main`；
- 本地或隔离容器运行不能外推为 staging 或 production 部署。

## 2. 状态轴

| 状态轴 | 允许值 | 判定规则 |
| --- | --- | --- |
| `design_state` | `proposed` / `approved` / `superseded` | 只表示方案状态 |
| `code_state` | `planned` / `in_progress` / `implemented_unmerged` / `merged_to_main` | `merged_to_main` 必须有提交为权威 `main` 祖先 |
| `verification_state` | `unverified` / `verified_branch` / `verified_main` | 必须绑定提交、命令、范围和结果 |
| `deployment_state` | `not_deployed` / `dev` / `staging` / `production` / `production_verified` | 必须绑定不可变 artifact 和环境证据 |

## 3. 当前快照

| 字段 | 当前事实 |
| --- | --- |
| 权威代码 | `main@3c51c2d1961cc2747bd2dcbadce4383e4380b96f`，与 `origin/main` 一致 |
| 集成候选 | `codex/final-enterprise-integration@3f46c4f9c44bc1fa13bafdb4f4bc5ce33cdbf44e` |
| 候选已整合 | 对象存储一致性；Sprint 0–3 manifest/冻结资产/确定性门禁；API 零 skip 门禁；RAG v6 Query 与冲突证据修复；状态 SSOT |
| 候选验证 | API 真实集成 307 passed/0 skipped；Worker 235 passed；RAG 263 passed；Web 188 passed 且生产构建通过；Sprint 2/3 dev/validation 均为 `release` |
| 最高证据环境 | `isolated-integration`；没有 staging 或 production 证据 |
| 本地运行 | 开发 Compose 服务可运行，但镜像仍是 `:local`，没有不可变 revision 可归因 |
| 生产部署 | `deployment_state=not_deployed`；`production_evidence=absent` |

## 4. 环境与门禁矩阵

| 环境/门禁 | 提交 | `code_state` | `verification_state` | 当前边界 |
| --- | --- | --- | --- | --- |
| local-dev Compose | artifact revision 未知 | `merged_to_main` 的旧基线代码可运行 | `unverified` | 容器健康不等于当前候选已部署 |
| API 隔离集成 | `3f46c4f9c44bc1fa13bafdb4f4bc5ce33cdbf44e` | `implemented_unmerged` | `verified_branch` | PostgreSQL、Redis、MinIO、Qdrant 使用独立 tmpfs；307 passed、0 skipped；迁移到 `20260822_0012`；清理后无测试容器、网络或新卷 |
| Sprint 0–3 资产与 manifest | `3f46c4f9c44bc1fa13bafdb4f4bc5ce33cdbf44e` | `implemented_unmerged` | `verified_branch` | 25 个 manifest 资产；Sprint 0 为 20 条，Sprint 1 为 30 条，Sprint 2 为 30 条，Sprint 3 为 48 条 |
| Sprint 2 确定性门禁 | 同上 | `implemented_unmerged` | `verified_branch` | dev 14/14、validation 8/8，均为 `release` |
| Sprint 3 v6 确定性门禁 | 同上 | `implemented_unmerged` | `verified_branch` | dev 24/24、validation 12/12，安全通过 12/12，均为 `release`；final 未加载、未执行 |
| GitHub Actions 配置 | 同上 | `implemented_unmerged` | `unverified` | workflow 已包含资产、确定性评测、四应用检查和 API 真实集成；尚无该候选的 CI run URL |
| Qdrant lifecycle CI | runner 已在 `main` | `planned` | `unverified` | 独立 runner 尚未接入 `.github/workflows/quality.yml` 必需检查 |
| staging / production | — | `planned` | `unverified` | 没有不可变镜像、部署、冒烟、SLO 或监控证据 |

## 5. 能力矩阵

### 5.1 已进入 main

| 能力 | `code_state` | `verification_state` | 证据与边界 |
| --- | --- | --- | --- |
| Sprint 0/1 入库、租户授权、Hybrid RAG、Citation、对话与反馈 | `merged_to_main` | `unverified` | 历史实现已在 main；未在当前 main 重新形成不可变运行报告 |
| Query Understanding v6 与 RAG fail-closed | `merged_to_main` | `unverified` | v6、reranker 不可用和含糊查询早停已在 main；冻结 v6 评测修复仍只在集成候选 |
| Qdrant 生命周期契约、初始化、重建、切换与回滚 | `merged_to_main` | `unverified` | 当前 main 基线 `3c51c2d`；CI 必需门禁仍缺失 |
| Worker XLSX/CSV/PPTX parser 与 OCR 适配器 | `merged_to_main` | `unverified` | API/Web 未开放对应格式；生产 ingestion 未注入 OCR engine |

### 5.2 已验证的集成候选

| 能力 | 来源 | `code_state` | `verification_state` | 边界 |
| --- | --- | --- | --- | --- |
| 对象存储 Object Write Intent、不可变写入、歧义提交读回和独立 Reconciler | `codex/object-storage-consistency@c924035522f4429205e7d5a6a71fc7c7eb5a3afb` | `implemented_unmerged` | `verified_branch` | API 真实集成覆盖迁移、MinIO 条件写入、恢复、lease 和多副本安全；未进入 main、未部署 |
| Sprint 0–3 SHA-256 manifest、validator、统一报告和 CI 门禁 | `codex/evaluation-ci-gates@e8a80f6ace096af518266089e3efc9fabc105956` | `implemented_unmerged` | `verified_branch` | dev/validation 确定性门禁通过；真实 LLM、成本预算和受保护 workflow 尚未实现 |
| Q18 与 v6 Query/冲突证据修复 | 同上 | `implemented_unmerged` | `verified_branch` | 冲突在生成前进入 `needs_clarification`；没有修改 SSE/HTTP 公共契约 |
| 当前状态 SSOT 与历史文档降级 | `codex/project-status-ssot@eb1f43f6165de45f2aa852d3da43887cda344728` | `implemented_unmerged` | `verified_branch` | 本文只有随集成候选进入 main 后才成为权威 main 状态 |

## 6. 集成候选已关闭事项

| ID | 原优先级 | 事项 | 候选状态 | 证据 |
| --- | --- | --- | --- | --- |
| STATUS-P0-01 | P0 | 冻结 Sprint 3 v6 dev/validation/final 资产和 fixture 哈希 | `verified_branch` | 24/12/12 划分、manifest 与 validator 已落地；final 被审批变量保护且未执行 |
| STATUS-P0-02 | P0 | Sprint 2 数据工程评测资产和 runner | `verified_branch` | 14/8/8 划分，覆盖解析、OCR 失败、去重、质量、Parent-Child 和权限 metadata |
| STATUS-P0-03A | P0 | Sprint 0–3 资产、确定性评测和 API 零 skip 接入 CI | `verified_branch` | 本地 workflow 契约测试与真实 runner 通过；仍需合并后的 GitHub CI run |
| STATUS-P0-04 | P0 | Q18 冲突证据决策 | `verified_branch` | Sprint 3 dev/validation 与 RAG 263 项测试通过，冲突路径零生成调用 |
| STATUS-P1-01 | P1 | 对象存储一致性 | `verified_branch` | API 真实集成 307 passed/0 skipped，迁移 `0012` 和 Reconciler 已验证 |

## 7. 唯一未完成清单

历史 Sprint 文档中的待办不再构成当前清单。

| ID | 优先级 | 工作 | 状态 | 完成定义 |
| --- | --- | --- | --- | --- |
| STATUS-P0-07 | P0 | 将最终集成候选进入 main 并复验 | `in_progress` | 先建立远端备份；审查集成 diff；合并到 main；基于新 main 运行必需检查并把本文 `authority` 改为 `authoritative` |
| STATUS-P0-08 | P0 | 将 Qdrant lifecycle runner 纳入 CI 必需检查 | `planned` | workflow 在隔离 Qdrant 上执行 lifecycle runner，失败或 skip 均阻断 |
| STATUS-P0-05 | P0 | 开放 XLSX/CSV 产品上传链路 | `planned` | API/Web 允许格式，真实上传走完整 ingestion，并有跨服务 E2E |
| STATUS-P0-06 | P0 | 为生产 ingestion 注入 OCR engine | `planned` | Worker 镜像安装并按配置注入 OCR；扫描 PDF 成功和不可用路径均有 E2E |
| STATUS-P1-03 | P1 | 受保护的 v6 真实 validation、延迟和成本预算 | `planned` | 只运行冻结 validation，绑定 commit/config/model，保存不可变报告；final 仍需单独审批 |
| STATUS-P1-02 | P1 | 置信度分级与条件化回答 | `planned` | 服务端证据指标输出 high/medium/low，契约、API、Web 和评测一致 |
| STATUS-P1-05 | P1 | 登录限流、持久审计和 cookie 写请求 CSRF 防护 | `planned` | 账号/IP 双桶限流；审计表和查询；Origin/Referer 或 token 校验；生产强制 Secure Cookie |
| STATUS-P1-06 | P1 | 可观测性、SLO、告警和备份恢复演练 | `planned` | 指标、trace、集中日志、积压/失败告警；PostgreSQL/MinIO/Qdrant 备份恢复有演练证据 |
| STATUS-P1-07 | P1 | staging 与不可变部署来源 | `planned` | 镜像 digest/revision、在线迁移、冒烟、回滚和环境记录可复核 |
| STATUS-P1-04 | P1 | 开放 PPTX 产品上传链路 | `planned` | API/Web/Worker 端到端通过并纳入回归 |
| STATUS-P2-01 | P2 | Claim-Evidence Validation | `planned` | 关键 claim 逐条校验 citation，unsupported/contradicted 不作为确定事实 |
| STATUS-P2-02 | P2 | 高风险人工审核路径 | `planned` | `needs_review` 契约、存储、权限、审计和只读审核接口闭环 |
| STATUS-P2-03 | P2 | 性能、容量和故障注入基线 | `planned` | 上传、ingestion、检索和生成具有 p50/p95/p99、容量模型及 Redis/Qdrant/MinIO/PostgreSQL 故障恢复证据 |

## 8. 风险与控制

| ID | 等级 | 当前事实 | 控制规则 |
| --- | --- | --- | --- |
| R-01 | 高 | 集成候选及三个来源分支均只存在本地 | 未建立远端备份且未进入 main 前，不把候选能力写成已交付 |
| R-02 | 高 | 没有 staging 或 production 证据 | 只表述为本地/隔离验证，不声称生产可用 |
| R-03 | 中 | Sprint 3 final 未执行 | final 继续冻结；只有新的明确审批才允许执行 |
| R-04 | 中 | 没有真实模型延迟与成本预算 | 确定性 `release` 不替代真实 LLM validation |
| R-05 | 高 | parser 与产品入口、OCR wiring 尚未闭环 | 完成 STATUS-P0-05、P0-06、P1-04 前，不表述为产品已支持 XLSX/CSV/PPTX/扫描 PDF |
| R-06 | 中 | 当前 Compose 使用开发账户、开放本地端口、非 TLS MinIO、未认证 Redis/Qdrant | 仅用于开发和隔离测试；不得直接作为生产部署清单 |
| R-07 | 低 | 现有依赖产生 Starlette/httpx、SQLAlchemy cartesian product、SWIG/fitz 弃用警告 | 建立独立技术债任务，升级或修正前保持告警可见，不以过滤方式隐藏 |

## 9. 验证证据

验证提交：`3f46c4f9c44bc1fa13bafdb4f4bc5ce33cdbf44e`，日期：2026-08-24。

| 验证 | 结果 |
| --- | --- |
| API 真实隔离集成 | 307 passed、0 skipped；JUnit 0 failure/0 error/0 skip；迁移至 `20260822_0012`；runner exit 0 |
| API 单元/条件集成收集 | 176 passed、131 skipped；这些 skip 来自未注入隔离资源，不能替代上一行零 skip 门禁 |
| Data Worker | 235 passed；Ruff check/format 通过 |
| RAG Service | 263 passed；Ruff check/format 通过 |
| Web | 188 passed；typecheck、lint、Next.js 生产 build 通过 |
| Sprint 2 deterministic | dev 14/14、validation 8/8，recommendation=`release` |
| Sprint 3 deterministic | dev 24/24、validation 12/12，recommendation=`release`；安全 12/12；final 未执行 |
| Compose/runner | 测试 Compose 解析通过；四个数据目录均为 tmpfs；真实 runner 清理后无测试容器、网络或新 Docker volume |

评测详细证据见 [RAG v6 修复报告](<./superpowers/reports/2026-08-23-rag-v6-query-conflict-remediation-report.md>)。该历史报告绑定原评测分支；本节记录本次最终集成候选的重新验证结果。

## 10. 更新责任

1. `owner` 更新事实，`approver` 复核证据。
2. 影响能力、迁移、契约、CI 或部署状态的变更必须同步更新本文，或明确记录 `status-impact: none`。
3. 分支测试不能替代 main 验证；main 验证不能替代 staging/production 证据。
4. `merged_to_main` 必须证明提交是权威 main 祖先；`verified_main` 必须绑定新的 main 提交和运行证据。
5. 运行健康必须能通过不可变 artifact digest/revision 归因，否则不提升部署状态。
6. 超过 `next_review` 未复核时，易变运行事实视为过期。

## 11. 变更记录

| 日期 | 基线 | 变更 |
| --- | --- | --- |
| 2026-08-22 | `3c51c2d1961cc2747bd2dcbadce4383e4380b96f` | 建立唯一状态与未完成清单，将历史 Sprint 文档降级为快照 |
| 2026-08-24 | `3f46c4f9c44bc1fa13bafdb4f4bc5ce33cdbf44e` | 记录对象存储、评测/CI、RAG v6 修复和 SSOT 的最终集成候选及完整隔离验证；保留 main、生产与真实模型边界 |
