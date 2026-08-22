# KnowledgeOS local Compose stack

This stack runs the complete local KnowledgeOS platform: PostgreSQL, Redis, Qdrant, MinIO, its bucket initializer, API, ingestion relay, object-write Reconciler, data worker, RAG service, and Web. It does not create tenants, users, knowledge bases, documents, or any other business test data.

## Start, inspect, and stop

Create a local configuration once. Keep `infra/compose/.env` untracked and set unique values for `AUTH_JWT_SECRET` and `RAG_INTERNAL_SERVICE_TOKEN`; the latter is shared only by API and RAG.

```bash
cd infra/compose
cp .env.example .env
docker compose --env-file .env config
docker compose --env-file .env up -d --build
docker compose --env-file .env ps
```

The `migrate`, `minio-init`, and `model-init` services are one-shot services. `Exited (0)` is their expected final state: `migrate` runs the idempotent `alembic upgrade head`, `minio-init` creates `knowledgeos-documents` with `mc mb --ignore-existing`, and `model-init` runs Worker `platform_init.py`. Success means BGE-M3 has been prewarmed with a real dense embedding and the configured Qdrant Collection exists with the required versioned contract. Worker and RAG start only after the platform initializer succeeds. The long-running application services, including the ingestion relay and object-write Reconciler, use `restart: unless-stopped`.

Use Compose for all application logs instead of a temporary terminal:

```bash
cd infra/compose
docker compose --env-file .env logs -f api ingestion-relay object-write-reconciler data-worker rag-service web
docker compose --env-file .env logs migrate minio-init model-init
docker compose --env-file .env restart api
```

Stop the stack while retaining every named volume:

```bash
cd infra/compose
docker compose --env-file .env down
```

Never use `docker compose down -v` for routine development. It would delete PostgreSQL, Redis, Qdrant, MinIO, and model-cache volumes.

## Document object-write recovery

Every API-owned document-object mutation has a durable PostgreSQL intent. Its state means:

- `reserved`: PostgreSQL accepted the immutable key and expected identity before MinIO was called.
- `object_verified`: MinIO HEAD matched the expected byte length and application SHA-256 metadata; final Document, ingestion job, and outbox facts are not yet proven.
- `referenced`: all authoritative facts match the intent. This is terminal, and the object is retained.
- `cleanup_pending`: authoritative facts are absent, but cleanup is deferred or being retried. The default safety grace is 600 seconds, measured from the PostgreSQL primary clock.
- `cleaned`: the exact orphan was confirmed absent after an idempotent delete. This is terminal.
- `manual_review`: facts, metadata, or repeated recovery attempts conflict. The intent continues to block another unresolved write for that family, and its object is always retained for an operator; automatic overwrite or deletion is prohibited.

The Reconciler checks PostgreSQL before every storage decision, operates independently of FastAPI lifespan, and never selects `referenced` or `manual_review` rows for deletion. Monitor the unresolved state counts and total backlog with:

```sql
SELECT state, count(*) AS intents
FROM document_object_write_intents
WHERE state IN ('reserved', 'object_verified', 'cleanup_pending', 'manual_review')
GROUP BY state
ORDER BY state;

SELECT count(*) AS backlog
FROM document_object_write_intents
WHERE state IN ('reserved', 'object_verified', 'cleanup_pending', 'manual_review');
```

Measure the oldest unresolved age using the same authoritative database clock:

```sql
SELECT clock_timestamp() - min(created_at) AS oldest_unresolved_age
FROM document_object_write_intents
WHERE state IN ('reserved', 'object_verified', 'cleanup_pending', 'manual_review');
```

Inspect failures and manual-review work without exposing object bodies or credentials:

```sql
SELECT id, tenant_id, state, attempt_count, failure_count,
       last_attempt_at, next_attempt_at, last_error
FROM document_object_write_intents
WHERE failure_count > 0
ORDER BY last_attempt_at DESC NULLS LAST, created_at
LIMIT 100;

SELECT id, tenant_id, knowledge_base_id, document_family_id, version,
       document_id, ingestion_job_id, object_key, expected_checksum,
       file_size_bytes, mime_type, last_error, completed_at
FROM document_object_write_intents
WHERE state = 'manual_review'
ORDER BY completed_at, id;
```

Do not turn either query into a bulk delete. A `manual_review` object is evidence needed to resolve the conflict and must remain in MinIO.

### Deployment and rollback order

Deploy in this order:

1. Apply additive migration `20260822_0012` and confirm `migrate` exits successfully.
2. Start `object-write-reconciler`; it remains idle when no intents exist.
3. Deploy the new API.
4. Observe backlog, oldest unresolved age, failure count, and `manual_review` count.
5. Optionally run `apps/data-worker/src/sync_documents.py` once in its default report-only, read-only mode for historical drift visibility.

The Reconciler never imports or invokes `sync_documents.py`; the command is an operator report for historical objects, not a recovery or deletion mechanism.

Rollback in this order:

1. Stop the new API and `object-write-reconciler` so no new intents are created or claimed.
2. Restore the old API.
3. Leave the additive intent table and enum in place.

Never downgrade migration `20260822_0012` while an intent is unresolved (`reserved`, `object_verified`, `cleanup_pending`, or `manual_review`). The downgrade refuses this state by design. Resolve or retain the rows and objects first; rollback of application processes does not require a schema downgrade.

## Isolated API integration tests

The API integration suite never shares the development Compose project or its named volumes. It
starts the temporary `docker-compose.test.yml` services on `5543`, `6480`, `9100`, and `6433`,
uses a separate PostgreSQL database/Redis DB/MinIO bucket/Qdrant collection, and stores the
PostgreSQL, Redis, MinIO, and Qdrant data paths on tmpfs. The runner removes only those
isolated containers and their network, then fails if the run created any Docker volume. It
never uses `down -v`; development volumes remain outside the test project and untouched.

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
| Object-write Reconciler | none | no listening port | Reference-first recovery for incomplete API document-object writes |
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
