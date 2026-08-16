# KnowledgeOS cross-service contracts

This directory contains versioned, transport-neutral contracts shared by the API and future independent services.

## Ingestion job queued event v1

`ingestion-job-event.v1.json` defines the field set carried as Redis Streams message values. The default stream is `knowledgeos:ingestion:v1`; the API may override that name through `INGESTION_STREAM_NAME`.

The delivery guarantee is **at least once**. Duplicate events are expected and are not an error. A worker must re-read PostgreSQL with `job_id` and `tenant_id`; it must never trust the stream message as the source of document status, authorization, file location, or content. The worker must claim work through an atomic database state transition so duplicate events cannot process the same queued job twice.

Events contain only identifiers and routing metadata. They must not carry document content, object-storage credentials or signed URLs, user cookies, JWTs, or other secrets.
