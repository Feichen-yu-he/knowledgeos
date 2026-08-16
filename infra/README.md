# KnowledgeOS local Compose stack

This stack runs the complete local KnowledgeOS platform: PostgreSQL, Redis, Qdrant, MinIO, its bucket initializer, API, data worker, RAG service, and Web. It does not create tenants, users, knowledge bases, documents, or any other business test data.

## Start, inspect, and stop

Create a local configuration once. Keep `infra/compose/.env` untracked and set unique values for `AUTH_JWT_SECRET` and `RAG_INTERNAL_SERVICE_TOKEN`; the latter is shared only by API and RAG.

```bash
cd infra/compose
cp .env.example .env
docker compose --env-file .env config
docker compose --env-file .env up -d --build
docker compose --env-file .env ps
```

The `migrate`, `minio-init`, and `model-init` services are one-shot services. `Exited (0)` is their expected final state: `migrate` runs the idempotent `alembic upgrade head`, `minio-init` creates `knowledgeos-documents` with `mc mb --ignore-existing`, and `model-init` runs Worker `platform_init.py`. Success means BGE-M3 has been prewarmed with a real dense embedding and the configured Qdrant Collection exists with the required versioned contract. Worker and RAG start only after the platform initializer succeeds. All four long-running application services use `restart: unless-stopped`.

Use Compose for all application logs instead of a temporary terminal:

```bash
cd infra/compose
docker compose --env-file .env logs -f api data-worker rag-service web
docker compose --env-file .env logs migrate minio-init model-init
docker compose --env-file .env restart api
```

Stop the stack while retaining every named volume:

```bash
cd infra/compose
docker compose --env-file .env down
```

Never use `docker compose down -v` for routine development. It would delete PostgreSQL, Redis, Qdrant, MinIO, and model-cache volumes.

## Isolated API integration tests

The API integration suite never shares the development Compose project or its named volumes. It
starts the temporary `docker-compose.test.yml` services on `5543`, `6480`, `9100`, and `6433`,
uses a separate PostgreSQL database/Redis DB/MinIO bucket/Qdrant collection, and removes only
those no-volume containers after the run.

```bash
cd infra/compose
cp .env.test.example .env.test
cd ../..
bash infra/scripts/run-api-integration-tests.sh
```

Do not point any `TEST_*` variable at the development database, Redis URL, MinIO bucket, or
Qdrant collection. `apps/api/tests/conftest.py` rejects an exact development-resource match
before integration tests execute.

## Service topology and endpoints

| Service | Host endpoint | Container endpoint | Purpose |
| --- | --- | --- | --- |
| Web | `http://127.0.0.1:3000/login` | `web:3000` | Browser UI; proxies `/api/v1/*` to API |
| API | `http://127.0.0.1:8000/api/v1/health` | `api:8000` | HTTP API and authentication |
| RAG | `http://127.0.0.1:8100/openapi.json` | `rag-service:8000` | Internal evidence retrieval |
| PostgreSQL | `127.0.0.1:5433` | `postgres:5432` | Authoritative data and Alembic migrations |
| Redis | `redis://127.0.0.1:6380/0` | `redis://redis:6379/0` | Ingestion Streams and worker coordination |
| Qdrant | `http://127.0.0.1:6333` | `qdrant:6333` | BGE-M3 vector collection |
| MinIO API | `http://127.0.0.1:9000` | `minio:9000` | S3-compatible original document storage |
| MinIO Console | `http://127.0.0.1:9001` | `minio:9001` | Local object-store administration |

The default local PostgreSQL account is `knowledgeos` / `knowledgeos` with database `knowledgeos`; Redis and Qdrant have no authentication in this development-only stack. MinIO credentials are set only in untracked `compose/.env`; do not publish them.

The host ports `5433` and `6380` intentionally avoid the developer machine's Homebrew PostgreSQL and Redis. Host-run API/Worker processes must use those ports, while Compose application containers always use `postgres:5432` and `redis:6379` on the isolated `knowledgeos-network`.

## Startup checks before E2E

```bash
cd infra/compose
docker compose --env-file .env ps
curl --fail http://127.0.0.1:8000/api/v1/health
curl --fail http://127.0.0.1:8100/openapi.json
curl --fail http://127.0.0.1:3000/login
docker compose --env-file .env exec -T redis redis-cli XINFO GROUPS knowledgeos:ingestion:v1
```

`data-worker` deliberately has no fake HTTP health endpoint. Verify it is running with `docker compose ps data-worker`, inspect its logs, and confirm that the `data-workers` Redis consumer group exists.

## BGE-M3 model prewarm and offline runtime

`model-init` is the only service permitted to download BGE-M3. It runs Worker `platform_init.py`, which performs the same `BgeM3Embedder.warmup()` used before queue consumption and then creates or validates the configured Qdrant Collection. Its success marker is `KNOWLEDGEOS_PLATFORM_INIT_OK`. By default, Compose uses the TLS-verified `https://hf-mirror.com` Hugging Face endpoint because some local Docker DNS configurations cannot reach the official endpoint; set `HF_ENDPOINT` in the invoking shell to use another compatible endpoint.

```bash
cd infra/compose
docker compose --env-file .env up -d --build model-init data-worker rag-service
docker compose --env-file .env logs model-init
docker compose --env-file .env logs --tail=100 data-worker rag-service
docker compose --env-file .env exec -T redis redis-cli XINFO GROUPS knowledgeos:ingestion:v1
```

`knowledgeos-model-cache` is mounted at `/var/lib/knowledgeos/models` in model initialization, Worker, and RAG. Worker and RAG set `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`; a missing or incomplete cache therefore fails startup rather than silently retrying a network download. A new Qdrant volume is safe because `model-init` creates and validates the Collection before RAG's first startup; RAG does not rely on a restart to self-heal collection absence. Do not delete or recreate the development model or Qdrant volumes to troubleshoot a failure. First inspect `model-init` logs and the model version/path configuration. If logs show `Network is unreachable` or TLS EOF, verify Docker DNS/egress and the configured `HF_ENDPOINT`; do not disable TLS verification. Any cache deletion or replacement needs explicit approval.

## Data preservation and scope

Existing volumes retain all business data:

- `knowledgeos-postgres-data`
- `knowledgeos-redis-data`
- `knowledgeos-qdrant-data`
- `knowledgeos-minio-data`
- `knowledgeos-model-cache`

This Compose file contains no RAG or ingestion business implementation and does not reset data. The development-only accounts, open localhost ports, non-TLS MinIO, and unauthenticated Redis/Qdrant are not production security controls. TLS, reverse proxies, monitoring, Kubernetes, cloud deployment, backups, and production secrets management remain outside this Sprint scope.
