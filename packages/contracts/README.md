# KnowledgeOS cross-service contracts

This directory contains versioned, transport-neutral contracts shared by the API, the RAG Service, the Data Worker, the Web frontend, and the evaluation harness.

Contracts are frozen by the coordination window. Changing a frozen contract requires a new version file plus an entry in `docs/协作状态.md`; in-flight consumers keep using the version they started from.

## Contract index

| Contract | File | Version | Status | Consumers |
| --- | --- | --- | --- | --- |
| Ingestion job queued event | `ingestion-job-event.v1.json` | v1 | Frozen (Sprint 0) | API (producer), Data Worker (consumer) |
| Public conversation Q&A API | `conversations-api.openapi.v1.json` | v1 | Frozen (Sprint 1, 2026-08-16) | Web, API, E2E |
| Internal RAG answers stream | `rag-answers-stream.v1.json` | v1 | Frozen (Sprint 1, 2026-08-16) | API (caller), RAG Service (implementer) |
| Sprint 1 Q&A evaluation line | `evaluation-sprint1-qa.v1.json` | v1 | Frozen (Sprint 1, 2026-08-16) | E2E window, evaluation validator |
| Evaluation manifest | `evaluation-manifest.v1.json` | v1 | Approved (2026-08-22) | Asset validator, all evaluation runners |
| Unified evaluation report | `evaluation-report.v1.json` | v1 | Approved (2026-08-22) | Deterministic and real runners, CI |
| Sprint 2 data-engineering evaluation line | `evaluation-sprint2-data-engineering.v1.json` | v1 | Approved (2026-08-22) | Data Worker evaluation runner |
| Sprint 3 v6 Query evaluation line | `evaluation-sprint3-query.v1.json` | v1 | Approved (2026-08-22) | RAG deterministic and real runners |

## Ingestion job queued event v1

`ingestion-job-event.v1.json` defines the field set carried as Redis Streams message values. The default stream is `knowledgeos:ingestion:v1`; the API may override that name through `INGESTION_STREAM_NAME`.

The delivery guarantee is **at least once**. Duplicate events are expected and are not an error. A worker must re-read PostgreSQL with `job_id` and `tenant_id`; it must never trust the stream message as the source of document status, authorization, file location, or content. The worker must claim work through an atomic database state transition so duplicate events cannot process the same queued job twice.

Events contain only identifiers and routing metadata. They must not carry document content, object-storage credentials or signed URLs, user cookies, JWTs, or other secrets.

## Public conversation Q&A API v1

`conversations-api.openapi.v1.json` is the OpenAPI 3.1 definition of the five second-stage public endpoints:

- `POST /api/v1/conversations`
- `GET /api/v1/conversations`
- `GET /api/v1/conversations/{conversation_id}`
- `POST /api/v1/conversations/{conversation_id}/messages:stream` (SSE)
- `POST /api/v1/messages/{message_id}/feedback`

Invariants the API window must honor:

- The API is the only browser entry point; public requests must not contain model names, temperatures, reranker parameters, raw actor objects, internal tokens, or any permission-widening field.
- A requested `knowledge_base_ids` list can only narrow the server-side authorized scope; unauthorized ids are silently dropped.
- The stream is consumed with `fetch` + `ReadableStream` (POST is not supported by `EventSource`); client disconnect must cancel the upstream RAG stream.
- Citation display data comes from PostgreSQL, never from model text; document/chunk object ids are not exposed to the browser.

## Internal RAG answers stream v1

`rag-answers-stream.v1.json` defines the JSON request body and the SSE event payloads for `POST /internal/v1/answers:stream`, the only second-stage RAG entry point for the API. Key invariants:

- Carries `trace_id`, a trusted actor summary, the API-computed authorized scope, the query, restricted short-term history (default 4–6 saved messages), and a fixed server-side `retrieval_config_version`.
- The RAG Service never expands the scope and never accepts caller-controlled retrieval parameters.
- Evidence ids are per-run (`E1`, `E2`, ...); the model may only cite those ids, and the API re-verifies every final citation against PostgreSQL `ready + is_current` facts.
- The stream ends with exactly one terminal event (`completed`, `refusal`, or `error`).

The existing Sprint 0 endpoint `POST /internal/v1/retrievals/vector-search` stays unchanged and in service.

## Sprint 1 Q&A evaluation line v1

`evaluation-sprint1-qa.v1.json` is the JSON Schema for each line of the second-stage Q&A evaluation JSONL (`docs/evaluation/sprint1-qa-v1.jsonl`, produced by the E2E window). The category set and required distribution are described in `docs/evaluation/sprint1-qa.README.md`, which must ship together with the data file; the validator script enforces both the line structure and the distribution, mirroring the Sprint 0 pattern (`scripts/validate_sprint0_evaluation.py`).

Evaluation assets never contain tenant ids, user ids, object keys, chunk ids, model keys, or credentials.

## Sprint 0–3 evaluation quality contracts

The manifest hashes the raw repository bytes of every evaluation JSONL and fixture. The
standard-library validator also proves that the frozen commit is an ancestor and that the bytes
have not changed since that commit. Evaluation report v1 is shared by deterministic and real
runners; a failing case always carries at least one actionable reason. Sprint 2 and Sprint 3 final
assets are validated and frozen during development but are not executed without the protected
final approval boundary.
