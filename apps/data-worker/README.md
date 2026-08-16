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

At startup the worker creates or validates `knowledgeos-bge-m3-v1`: a single 1024-dimensional dense vector with cosine distance. An incompatible existing collection stops startup. Point IDs are the same pre-generated UUIDs used for PostgreSQL `document_chunks.id`; payload contains filterable tenant/knowledge-base/document IDs, version, status, source metadata, chunk metadata, embedding/parser/chunker versions, and optional content—never object keys or credentials.

`ready` now means that every current-version chunk has been embedded, durably upserted and verified in Qdrant, and then committed with the final PostgreSQL state. Reprocessing deletes old document points first. If PostgreSQL finalization fails after Qdrant upsert, the worker makes a best-effort point deletion and leaves the Redis message pending for recovery.

Redis `NOGROUP` responses during reads, pending recovery, heartbeats, or ACKs cause the Worker to recreate the configured group with `MKSTREAM` and retry the Redis operation. The service's terminal-state ACK rule is unchanged: a queued/running task is never ACKed merely because Redis restarted.

Continuous `NOGROUP` responses use `WORKER_REDIS_NOGROUP_MAX_ATTEMPTS` (default 3) with a linear `WORKER_REDIS_NOGROUP_BACKOFF_MS` delay (default 250ms). Once exhausted, that Redis operation returns without ACKing a non-terminal message; the normal polling loop tries again later.

OCR, Hybrid Search, reranking, LLM generation, Citation, and the RAG service are outside this worker.
