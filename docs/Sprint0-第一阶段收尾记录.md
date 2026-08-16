# Sprint 0 第一阶段收尾记录

日期：2026-08-15

## 已完成的闭环

- 本地 Compose 统一运行 Web、API、Data Worker、RAG、PostgreSQL、Redis、MinIO 和 Qdrant；开发数据卷未在本轮收尾中清理。
- 文档支持 PDF、DOCX、Markdown、TXT 上传，MinIO 原件保存，Redis Streams 异步处理，结构化 Chunk、BGE-M3 向量和 Qdrant 索引。
- 服务端执行租户与知识库授权；检索结果会再以 PostgreSQL 的 `ready + is_current` 事实过滤，防止删除、失败或历史版本泄漏。
- 文档软删除已验证：删除任务完成后文档不可检索，原始对象与审计型元数据按软删除策略保留。
- 新增不可变文档版本：`POST /api/v1/documents/{document_id}/versions` 创建非当前候选版本。旧版在候选版本处理成功前继续提供证据；Worker 成功写入新 Chunk 和向量后，在 PostgreSQL 事务内切换 `is_current`，再清理旧版向量。
- 管理页可区分“当前版本 / 历史版本”，仅允许有管理权限的用户为当前 `ready` 或 `failed` 文档上传新版本。

## 验证证据

| 范围 | 结果 |
| --- | --- |
| API 静态与单元测试 | `ruff` 通过；21 通过，20 个集成用例在未配置独立资源时安全跳过 |
| API 隔离集成测试 | 13/13 通过；临时 PostgreSQL、Redis、MinIO、Qdrant 不使用开发数据卷 |
| Data Worker | `ruff` 通过；56 通过 |
| RAG Service | 既有单元测试保持通过（23） |
| Web | 72 通过；`typecheck`、`lint`、生产 `build` 通过 |
| 版本真实 E2E | 新建隔离租户：v1 `ready` 可检索；v2 上传响应为 `is_current=false`；v2 `ready` 后检索只返回 v2，Qdrant 旧版 Point=0、新版 Point=1 |
| 评测资产 | `docs/evaluation/sprint0-retrieval-v1.jsonl` 20 条，结构校验通过 |

## 可重复执行

```bash
python3 scripts/validate_sprint0_evaluation.py

cd infra/compose
cp .env.test.example .env.test
cd ../..
bash infra/scripts/run-api-integration-tests.sh
```

GitHub Actions 工作流位于 `.github/workflows/quality.yml`：它覆盖评测资产、API/Worker/RAG/Web 静态与单元验证，以及 API 的隔离集成测试。

## 仍明确不属于第一阶段

Hybrid Search、Reranker、LLM 回答、Citation 组装、对话历史、Agent、外部连接器、浏览器自动化 E2E、生产级监控/密钥管理均未并入 Sprint 0；它们是第二阶段及之后的工作，不应被表述为已交付功能。
