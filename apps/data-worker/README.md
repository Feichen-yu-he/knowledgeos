# KnowledgeOS Data Worker

The Sprint 0 data worker consumes `ingestion_job.queued` events from Redis Streams. PostgreSQL is the authority: every event is strictly validated, then cross-checked against its job and document before an atomic `queued → running` claim.

## Run locally

```bash
cd apps/data-worker
cp .env.example .env
uv sync
uv run python src/main.py
```

Run platform model/vector-store readiness separately, without connecting to Redis or PostgreSQL:

```bash
uv run python src/platform_init.py
```

Run checks with `uv run pytest`, `uv run ruff check .`, and `uv run ruff format --check .`.

## Delivery behavior

At startup the worker creates `data-workers` (or `INGESTION_CONSUMER_GROUP`) with `MKSTREAM`; a pre-existing group is accepted. It drains its own pending messages (`XREADGROUP ... 0`), then uses `XAUTOCLAIM` to recover entries abandoned by prior consumer names. A cross-consumer claim is allowed only after `WORKER_PENDING_CLAIM_IDLE_MS` (five minutes by default). While processing, the worker refreshes the message's PEL idle time every `WORKER_PROCESSING_HEARTBEAT_MS`, so an active worker is not claimed prematurely.

Invalid or unsafe routing events are ACKed without changing PostgreSQL. Valid events are ACKed only after PostgreSQL has durably recorded a terminal job status, or after a verified terminal/idempotent no-op. A queued or active-running job is never ACKed. A running job whose `started_at` exceeds `WORKER_RUNNING_RECOVERY_AFTER_SECONDS` is atomically returned to `queued` and consumes one retry; if retries are exhausted it is persisted as `failed` and may be ACKed. Any final PostgreSQL transaction failure leaves the entry pending.

## Parser, chunking, embedding, and indexing

PDF (PyMuPDF), DOCX (`python-docx` headings), Markdown (ATX headings), and TXT are supported. Text is normalized for newlines/blank lines. Chunks prefer parser segments (pages, headings, paragraphs), target 700 characters and overlap 120 by default; both are environment-configurable within the required 500–800 and 80–150 ranges. Chunks have ordinal, content SHA-256, offsets, page/section metadata, parser/chunker version, source MIME/checksum, and document version.

Chunks are embedded using dense `BAAI/bge-m3` vectors (1024 dimensions), normalized by default, in batches of 8. `EMBEDDING_MAX_SEQUENCE_LENGTH=8192` preserves BGE-M3's long-context capability while remaining reasonable for local CPU use. Set `EMBEDDING_DEVICE` to a supported GPU device only when available; CPU is the default.

Before connecting a Consumer Group, the Worker eagerly loads BGE-M3 from `EMBEDDING_CACHE_DIR` and validates one minimal embedding. A model-download or load failure exits startup before any Redis message is claimed. Future Compose wiring should inject `EMBEDDING_CACHE_DIR` and mount the same directory as persistent writable storage; no TLS verification is disabled or bypassed.

Qdrant uses `knowledgeos-bge-m3-current` only as the logical Alias used by normal Worker writes and RAG reads. Physical Collections are versioned as `knowledgeos-${EMBEDDING_MODEL_VERSION}`; the initial physical Collection is `knowledgeos-bge-m3-v1`. Both use a single 1024-dimensional dense vector with cosine distance. Point IDs are the same pre-generated UUIDs used for PostgreSQL `document_chunks.id`; payload contains filterable tenant/knowledge-base/document IDs, version, status, source metadata, chunk metadata, embedding/parser/chunker versions, and optional content—never object keys or credentials.

`ready` now means that every current-version chunk has been embedded, durably upserted and verified in Qdrant, and then committed with the final PostgreSQL state. Reprocessing deletes old document points first. If PostgreSQL finalization fails after Qdrant upsert, the worker makes a best-effort point deletion and leaves the Redis message pending for recovery.

Redis `NOGROUP` responses during reads, pending recovery, heartbeats, or ACKs cause the Worker to recreate the configured group with `MKSTREAM` and retry the Redis operation. The service's terminal-state ACK rule is unchanged: a queued/running task is never ACKed merely because Redis restarted.

Continuous `NOGROUP` responses use `WORKER_REDIS_NOGROUP_MAX_ATTEMPTS` (default 3) with a linear `WORKER_REDIS_NOGROUP_BACKOFF_MS` delay (default 250ms). Once exhausted, that Redis operation returns without ACKing a non-terminal message; the normal polling loop tries again later.

OCR, Hybrid Search, reranking, LLM generation, Citation, and the RAG service are outside this worker.

## Qdrant lifecycle operations

The lifecycle contract is controlled by three environment variables:

```text
QDRANT_COLLECTION_NAME=knowledgeos-bge-m3-current
QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME=knowledgeos-bge-m3-v1
EMBEDDING_MODEL_VERSION=bge-m3-v1
```

`QDRANT_COLLECTION_NAME` is always the logical Alias. `QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME` must equal `knowledgeos-${EMBEDDING_MODEL_VERSION}` and must differ from the Alias. Rebuild, validation, snapshot, and cleanup operations address physical Collection names; normal Worker and RAG traffic addresses the Alias.

`platform-init` is the only automatic owner of initial Qdrant creation. On a fresh instance it creates the expected physical Collection, validates it, creates the Alias, and reads the mapping back. Ordinary Worker startup and Git import only validate existing state and fail closed before consuming work if the Alias, physical target, schema, or payload version is wrong. They never create or repair lifecycle state.

### Rebuild and switch

Run upgrades inside the maintenance fence below. Rebuild v2 with v2-only configuration while the live Alias still points to v1:

```bash
QDRANT_COLLECTION_NAME=knowledgeos-bge-m3-current \
QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME=knowledgeos-bge-m3-v2 \
EMBEDDING_MODEL_VERSION=bge-m3-v2 \
uv run python src/rebuild_collection.py --rebuild knowledgeos-bge-m3-v2
```

If rebuild fails after creating the physical target or after writing only some points, the
partial target is deliberately retained for inspection. An automatic rerun refuses to
overwrite that existing Collection. Keep the live Alias unchanged, inspect the retained
target and failure cause, then perform any cleanup or recovery as an explicit operator
action only after confirming snapshot and rollback requirements. The rebuild tool never
deletes a Collection automatically.

After count and payload-version validation and after persisting the v2 deployment configuration, switch the Alias atomically and verify it by readback:

```bash
QDRANT_COLLECTION_NAME=knowledgeos-bge-m3-current \
QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME=knowledgeos-bge-m3-v2 \
EMBEDDING_MODEL_VERSION=bge-m3-v2 \
uv run python src/rebuild_collection.py \
  --switch-alias knowledgeos-bge-m3-current \
  --to knowledgeos-bge-m3-v2
```

For rollback, stop traffic, restore the v1 deployment configuration first, and use the same guarded switch path with restored v1 Settings:

```bash
QDRANT_COLLECTION_NAME=knowledgeos-bge-m3-current \
QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME=knowledgeos-bge-m3-v1 \
EMBEDDING_MODEL_VERSION=bge-m3-v1 \
uv run python src/rebuild_collection.py \
  --switch-alias knowledgeos-bge-m3-current \
  --to knowledgeos-bge-m3-v1

QDRANT_COLLECTION_NAME=knowledgeos-bge-m3-current \
QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME=knowledgeos-bge-m3-v1 \
EMBEDDING_MODEL_VERSION=bge-m3-v1 \
uv run python src/platform_init.py
```

Only restart traffic after `platform-init` succeeds with the restored configuration.

### Maintenance fence

Perform embedding upgrades with business traffic and ingestion stopped, in this order:

1. Record the current Alias target and snapshot the old physical Collection.
2. Rebuild v2 with the v2-only environment while the live Alias remains on v1.
3. Validate the v2 total count and `embedding_model_version` count.
4. Persist the v2 deployment configuration.
5. Switch `knowledgeos-bge-m3-current` to v2 and read the mapping back.
6. Run `platform-init` with v2 configuration; do not start services if it fails.
7. Start RAG, Worker, and API, then run retrieval smoke tests.
8. Retain v1 throughout the observation period.

Rollback follows the reverse operational boundary: stop services, restore v1 configuration, switch the Alias to v1, run `platform-init`, and only then restart traffic.

If a physical Collection named `knowledgeos-bge-m3-current` exists, all lifecycle paths report an explicit conflict and stop. They never delete, rename, or migrate it automatically. Keep traffic stopped and perform an explicit operator-managed migration outside startup; do not remove the conflicting Collection until its data and rollback requirements have been independently resolved.

Old physical Collections are deliberately retained after switching so rollback remains available. A Qdrant Collection snapshot does not capture the deployment's logical intent: record the Alias-to-physical mapping separately from every snapshot.
