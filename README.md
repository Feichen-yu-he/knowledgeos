# KnowledgeOS

KnowledgeOS 是一个面向企业私有资料的知识库与受权检索平台。Sprint 0 第一阶段已交付“资料入库 → 异步处理 → 受权 Evidence Retrieval”的最小闭环：系统不生成 LLM 回答，只返回可追溯的原始证据。

## 第一阶段能力

- 基于 Cookie 会话的登录、租户隔离与知识库成员授权。
- 知识库创建与成员角色管理；支持 PDF、DOCX、Markdown、TXT 上传。
- MinIO 保存原件，Redis Streams 驱动异步解析、Chunk、BGE-M3 向量化与 Qdrant 索引。
- 文档处理状态、失败原因和人工重试；不可变版本切换与软删除索引清理。
- 服务端受权的 Dense Evidence Retrieval；结果含原始文件名、章节、页码、版本与相关度。
- 20 条 Sprint 0 检索评测资产、隔离 API 集成测试和 GitHub Actions 质量检查。

Hybrid Search、Reranker、LLM 回答、Citation 组装、对话历史与 Agent 属于后续阶段，不应被视为当前已交付功能。

## 快速启动

完整本地环境由 Docker Compose 管理。请先复制环境模板，并在未跟踪的 `.env` 中替换两个应用密钥：

```bash
cd infra/compose
cp .env.example .env
docker compose --env-file .env up -d --build
docker compose --env-file .env ps
```

入口：

- Web：<http://127.0.0.1:3000/login>
- API health：<http://127.0.0.1:8000/api/v1/health>
- RAG OpenAPI：<http://127.0.0.1:8100/openapi.json>

首次启动不自动创建业务账号或演示知识库。请按 [API 服务说明](apps/api/README.md) 中的本地 bootstrap 命令创建开发身份。

停止环境时保留数据卷：

```bash
cd infra/compose
docker compose --env-file .env down
```

不要在日常开发中使用 `docker compose down -v`。

## 工程结构

- `apps/web`：Next.js 管理与检索工作台。
- `apps/api`：FastAPI 业务事实、身份、授权、知识库与文档生命周期。
- `apps/data-worker`：Redis Streams 数据处理、解析、Chunk、Embedding、索引。
- `apps/rag-service`：内部受权向量候选检索。
- `packages/contracts`：跨服务事件契约。
- `infra/compose`：本地 Compose 与隔离集成测试基础设施。
- `docs/evaluation`：Sprint 0 检索评测资产。

## 验证

```bash
python3 scripts/validate_sprint0_evaluation.py
bash infra/scripts/run-api-integration-tests.sh
```

各应用的静态检查、单元测试和启动方式见其目录内 README。持续集成定义在 [`.github/workflows/quality.yml`](.github/workflows/quality.yml)。
