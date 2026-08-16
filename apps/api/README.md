# KnowledgeOS API Service

KnowledgeOS 的模块化单体业务后端，位于 Monorepo 的 `apps/api`。它承载用户、组织、权限、知识库、文档、会话、入库任务跟踪与基础审计等确定性业务边界。RAG 推理和异步数据处理分别属于 `apps/rag-service`、`apps/data-worker`，不在本服务内实现。

## Local development

For a host-run API, first start the backing services through `infra/compose`. The default host
ports are PostgreSQL `5433`, Redis `6380`, MinIO `9000`, Qdrant `6333`, and RAG `8100`; the
provided `.env.example` is aligned with those values.

```bash
cd apps/api
cp .env.example .env
uv sync --all-groups
uv run uvicorn main:app --app-dir src --reload --port 8000
```

OpenAPI: `http://localhost:8000/docs`  
Liveness probe: `GET /api/v1/health`

## Quality checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

## Layout

- `src/api`: HTTP routes, dependencies, and request/response schemas.
- `src/core`: configuration, logging, errors, and request correlation.
- `src/modules`: bounded domain modules: identity, tenant, knowledge-base, document, conversation, ingestion, audit, and operations.
- `src/repositories`: PostgreSQL persistence integration and data-access adapters.
- `src/services`: cross-domain business orchestration.
- `src/clients`: adapters for the independent RAG service, data worker, and object storage.
- `src/migrations`: Alembic database migrations.

## Sprint 0 delivered API surface

The migrations establish tenant-scoped metadata for tenants, users, roles, knowledge bases,
members, documents, persistent ingestion jobs and document chunks. `20260815_0004` adds the
single-current-version constraint for immutable document families.

The public API provides authentication, knowledge-base and member management, document upload,
document listing, retry, immutable version upload, soft deletion and authorized evidence retrieval.
The API is the business and authorization authority: it writes document metadata and ingestion jobs,
publishes Redis routing events, validates RAG candidates against PostgreSQL `ready + is_current`
metadata, and applies the server-only relevance threshold. It does not parse files, create vectors
or generate LLM answers.

See `/openapi.json` for the executable contract. The default public prefix is `/api/v1`.

## Local authentication bootstrap

After applying migrations, create local-only demo identity data explicitly:

```bash
PYTHONPATH=src uv run python -m modules.identity.bootstrap \
  --tenant-name "Acme" \
  --tenant-slug acme \
  --admin-email admin@example.test \
  --admin-password "choose-a-unique-local-password" \
  --admin-display-name "Local Admin"
```

The command refuses non-development environments. It is for local development and demos only;
production provisioning must use an approved identity-management workflow.

Local login matches a single tenant-local email address and has no tenant selector. A local email
address that exists in more than one tenant therefore cannot sign in until the duplicate is
resolved. This is an intentional Sprint 0 local-auth simplification, not the production identity
model.

## Development/test identity seeder

For E2E checks that need two local users in the same tenant, run this explicit, non-HTTP command:

```bash
PYTHONPATH=src uv run python -m modules.identity.development_seed \
  --tenant-name "Acme" \
  --tenant-slug acme-e2e \
  --admin-email admin@example.test \
  --admin-password "choose-a-unique-local-password" \
  --admin-display-name "Local Admin" \
  --employee-email employee@example.test \
  --employee-password "choose-a-different-local-password" \
  --employee-display-name "Local Employee"
```

It is idempotent for the tenant slug and the two tenant-local email addresses. It creates or
reactivates the `admin`, `knowledge_manager`, and `employee` roles, and refuses production-like
environments. Never use it as a production provisioning workflow.

## Isolated integration tests

Integration tests never use the development database, Redis Stream, MinIO bucket, or Qdrant
collection. Configure all of `TEST_DATABASE_URL`, `TEST_REDIS_URL`,
`TEST_OBJECT_STORAGE_BUCKET`, and `TEST_QDRANT_COLLECTION_NAME` to dedicated test resources.
Each pytest invocation assigns a distinct `knowledgeos:test:<run-id>` Redis Stream and only
deletes that Stream. If the four variables are not configured, integration tests are skipped.
