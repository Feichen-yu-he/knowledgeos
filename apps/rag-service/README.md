# KnowledgeOS RAG Service

Internal-only first-stage RAG service for authorized BGE-M3 dense-vector retrieval. It has no
browser login, no Cookie/JWT parsing, no PostgreSQL writes, and no public frontend entrypoint.

## Contract

`POST /internal/v1/retrievals/vector-search` requires the
`X-KnowledgeOS-Internal-Token` header, validated with a constant-time comparison against
`RAG_INTERNAL_SERVICE_TOKEN`. Missing or invalid tokens receive `401`. Never send this token,
browser cookies, JWTs, or authorization headers in request bodies.

The backend supplies the authenticated actor and its already-authorized `knowledge_base_ids`:

```json
{
  "trace_id": "c08180f8-1527-4ab6-b6d1-0e7be7ce0d0e",
  "actor": {"user_id": "uuid", "tenant_id": "uuid", "role_codes": ["employee"]},
  "knowledge_base_ids": ["uuid"],
  "query": "设备有哪些告警？",
  "top_k": 8
}
```

The service never expands this list. For every Qdrant query it applies **before retrieval**:

- `tenant_id == actor.tenant_id`
- `knowledge_base_id IN knowledge_base_ids`
- `document_status == ready`
- `embedding_model_version == EMBEDDING_MODEL_VERSION`

An empty knowledge-base list returns `{ "results": [] }` without embedding or Qdrant access.
Results are score-descending and are fail-closed: malformed, cross-tenant, unauthorized,
not-ready, or version-mismatched payloads are discarded.

`content` is replicated from Qdrant payload only to return evidence efficiently. PostgreSQL
remains the authoritative source for Chunk text and metadata.

## Startup safety

At startup the service refuses to run unless `QDRANT_COLLECTION_NAME` exactly matches
`knowledgeos-${EMBEDDING_MODEL_VERSION}`, exists, has one dense vector, is 1024-dimensional,
and uses Cosine distance. It then loads BGE-M3 from `EMBEDDING_CACHE_DIR` (default
`/var/lib/knowledgeos/models`) and creates one fixed, non-sensitive validated embedding. The
service is not ready until both checks succeed; this moves model cold-start latency out of the
first business retrieval. Configure with `.env.example` as a template.

## Development

```bash
cd apps/rag-service
cp .env.example .env
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run uvicorn main:app --app-dir src --reload
```

Structured retrieval logs contain IDs/counts/timings/error category only: no internal token,
JWT, Cookie, complete query, Chunk content, or object-storage key.

This stage deliberately does not implement Hybrid Search, Reranking, LLM generation, context
assembly, citations, conversations, or frontend routes.
