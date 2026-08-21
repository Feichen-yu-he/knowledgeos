# KnowledgeOS RAG Service

Internal-only RAG service: authorized hybrid retrieval, reranking, context assembly,
citation-grounded answer generation, and the internal SSE answer stream. It has no
browser login, no Cookie/JWT parsing, no PostgreSQL writes, and no public frontend
entrypoint.

## Contract

`POST /internal/v1/retrievals/vector-search` (Sprint 0) keeps its existing behavior.

`POST /internal/v1/answers:stream` (Sprint 1, contract
`packages/contracts/rag-answers-stream.v1.json`) requires the
`X-KnowledgeOS-Internal-Token` header and takes:

```json
{
  "trace_id": "c08180f8-1527-4ab6-b6d1-0e7be7ce0d0e",
  "actor": {"user_id": "uuid", "tenant_id": "uuid", "role_codes": ["employee"]},
  "knowledge_base_ids": ["uuid"],
  "query": "设备有哪些告警？",
  "history": [],
  "retrieval_config_version": "v1"
}
```

The response is one Server-Sent Events stream, framed as
`event: <name>\ndata: <json>\n\n`, with events `status` (retrieving / reranking /
generating / validating / degraded), `delta`, and exactly one terminal event:
`completed` (result_type `answered` | `degraded`, answer, citations, statistics,
degradation_reasons), `refusal` (refused_no_scope / refused_no_evidence /
needs_clarification / failed), or `error`. Unknown `retrieval_config_version`
values are rejected with HTTP 422 before the stream starts.

The service never expands the supplied knowledge-base scope. Every retrieval path
forces tenant, knowledge-base, ready, current-version, and not-deleted conditions;
the API re-verifies every final citation against PostgreSQL.

## Pipeline

A one-way LangGraph state graph:

```text
authorize_scope → query_understand → (refuse | retrieve_parallel → fuse
  → rerank → (refuse | build_context → evidence_decision
  → (generate → validate_citations | refuse))) → END
```

- **Keyword channel**: read-only PostgreSQL FTS (`RAG_DATABASE_URL`) over
  `document_chunks.search_vector` (`tsvector('simple')` + GIN), query side
  `plainto_tsquery('simple', ...)` built from the same jieba token stream the
  worker writes. Unconfigured or failing channel degrades, never fabricates.
- **Vector channel**: existing self-owned Qdrant client, Top 40, same filters.
- **Fusion**: Reciprocal Rank Fusion (`RRF_K=60`), chunk-id dedup, same-document
  adjacent-chunk density reduction, capped at `HYBRID_CANDIDATE_LIMIT`.
- **Reranker**: `BAAI/bge-reranker-v2-m3` cross-encoder (Top `RERANKER_TOP_K=8`);
  when unavailable or disabled, the pipeline fails closed without answer generation
  (`needs_clarification` for an already-ambiguous query, otherwise `failed`).
- **Context**: token budget (`CONTEXT_MAX_TOKENS=6000`), at most
  `CONTEXT_MAX_EVIDENCE=5` evidence blocks, per-document diversity cap, version /
  position completeness tie-break. Each evidence gets a run-local `E1..En` id.
- **Generation**: `ChatProvider` protocol, default DeepSeek OpenAI-compatible
  streaming. Failures are classified (auth / rate_limit / timeout / upstream_5xx /
  contract) and mapped to safe refusals. Citation ids are validated inline during
  streaming; the first unknown id aborts generation.
- **Safety**: empty scope, no evidence, low relevance, both channels down, provider
  failure, or citation validation failure all produce a refusal; the generation
  model is never called without evidence, and no answer is fabricated.

Historical `evidence` references in `history` are untrusted: each is re-validated
against the current tenant / scope / `ready` / `is_current` facts before it may
enter the Context; stale entries are dropped.

## Search-text tokenization contract (shared with the data worker)

`retrieval/tokenization.py::normalize_search_text` is the canonical function for
both sides: NFKC normalize + lowercase, split into CJK / non-CJK runs, CJK runs
through jieba (default dictionary, HMM on), non-CJK runs into `[a-z0-9]+`
identifier tokens, tokens space-joined. The worker must persist exactly this
string into `document_chunks.search_text`; PostgreSQL derives `search_vector`
with the `simple` config, so any write/read token divergence silently destroys
keyword recall. Query-side only, a small stopword list is removed before building
the tsquery (negation words are deliberately never stopworded).

## Startup safety

The service refuses to run unless `QDRANT_COLLECTION_NAME` matches
`knowledgeos-${EMBEDDING_MODEL_VERSION}` and the collection passes its schema
checks. It then warms BGE-M3, the jieba dictionary, the read-only PostgreSQL pool
(fail-fast `SELECT 1`), the reranker, and validates provider/prompt configuration
(`PROMPT_VERSION` must exist in `retrieval/prompts.py`, `LLM_API_KEY` must be
set). Configure with `.env.example` as a template; real secrets only live in the
untracked environment file.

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

Logs carry IDs, counts, timings, and error categories only: no internal token,
JWT, Cookie, complete query, Chunk content, prompt body, or object-storage key.
