# Object Storage and PostgreSQL Consistency Design

**Date:** 2026-08-22
**Status:** Approved design
**Base commit:** `3c51c2d1961cc2747bd2dcbadce4383e4380b96f`
**Branch:** `codex/object-storage-consistency`

## 1. Problem statement

KnowledgeOS currently writes an uploaded object to MinIO before it creates the
`Document`, `IngestionJob`, and ingestion outbox facts in PostgreSQL. If the database
operation fails, the API rolls back and immediately deletes the object. This is safe for
a failure known to occur before commit, but it is unsafe when `commit()` returns an
error after PostgreSQL may already have committed. In that case the compensation can
delete an object referenced by a committed document and queued ingestion job.

The current flow has two additional recovery gaps:

- An API crash after the object write and before the database transaction leaves an
  orphan object with no durable operation record.
- Version upload holds PostgreSQL locks on the current document family while it calls
  MinIO. A slow or unavailable object store therefore extends database lock duration and
  can block concurrent lifecycle operations.

The existing `sync_documents.py` command reports object/database drift, but it is a
read-only, whole-prefix scan. It does not establish ownership, a safe deletion grace
period, retries, leases, or an auditable operation state.

## 2. Goals

This change must:

1. Prevent automatic deletion of an object that may be referenced by committed
   PostgreSQL facts.
2. Preserve a durable recovery fact before the first object-store mutation.
3. Ensure MinIO calls do not occur while document-family database locks are held.
4. Recover safely from API process crashes and ambiguous PostgreSQL or MinIO outcomes.
5. Keep the existing upload and version HTTP paths, request bodies, successful `201`
   response schemas, Web behavior, ingestion event, and Worker behavior unchanged.
6. Support multiple recovery-process replicas with leases and idempotent operations.
7. Expose safe operational evidence through database state and structured logs.

## 3. Non-goals

This P0 does not add:

- presigned or browser-direct uploads;
- a public upload-session API;
- a request-level `Idempotency-Key` contract;
- automatic deletion of objects belonging to referenced or soft-deleted documents;
- whole-bucket automatic garbage collection;
- changes to the Data Worker, RAG Service, Qdrant lifecycle, Web, ingestion event, or
  RAG SSE contracts;
- object restoration when an external administrator deletes an already referenced
  object;
- retention-based purging of completed intent history.

## 4. Chosen architecture

The API uses a durable **Object Write Intent** and a separate **Object Write
Reconciler**.

```text
short transaction A
  authorize and reserve document/family/version/object key
  insert Object Write Intent(state=reserved)
  commit and release locks
        |
        v
write immutable MinIO object outside all document-family locks
HEAD and verify length plus KnowledgeOS SHA-256 metadata
        |
        v
short transaction B
  revalidate business preconditions
  insert Document + IngestionJob + ingestion outbox
  set Intent(state=referenced)
  commit atomically
```

The Reconciler owns incomplete intents after request failure or process death. It always
queries PostgreSQL before considering object deletion and only deletes when both the
absence of a document reference and the exact identity of the intent-owned object have
been established.

## 5. Data model

Add migration `20260822_0012` and ORM model
`document_object_write_intents`.

### 5.1 State

Use the PostgreSQL enum `document_object_write_state`:

- `reserved`: the operation was durably reserved; object presence is not yet trusted.
- `object_verified`: a HEAD readback matched the key, length, and expected SHA-256
  metadata.
- `referenced`: `Document`, `IngestionJob`, and outbox were committed and match the
  intent. This is a successful terminal state.
- `cleanup_pending`: no committed reference is known and cleanup is due after the
  configured safety boundary.
- `cleaned`: absence of the intent-owned object was confirmed. This is a successful
  terminal state.
- `manual_review`: state or metadata conflicts make automatic mutation unsafe. This is a
  fail-closed terminal state until an operator explicitly resolves it.

### 5.2 Columns

The table contains:

- `id UUID` primary key: operation identifier.
- `document_id UUID` unique and non-null: ID reserved for the future document. It is not
  a foreign key because the document deliberately does not exist during reservation.
- `ingestion_job_id UUID` unique and non-null: ID reserved for the future ingestion job
  and its same-ID outbox row. It is not an early foreign key for the same reason.
- `tenant_id UUID` and `knowledge_base_id UUID`.
- `document_family_id UUID` and positive `version`.
- `source_document_id UUID NULL`: the current source document for a version upload;
  null for an initial upload.
- `object_key varchar(1024)` unique and non-null.
- `expected_checksum varchar(128)`, `file_size_bytes`, and `mime_type`.
- `state document_object_write_state`.
- `trace_id varchar(255)` containing only the normalized safe trace identifier.
- `next_attempt_at`, `attempt_count`, `failure_count`.
- `lease_owner`, `lease_expires_at`.
- `last_attempt_at`, `last_error varchar(1000)`.
- `object_verified_at`, `referenced_at`, `cleanup_after`, `completed_at`, and
  `created_at`.

No document content, credentials, signed URLs, cookies, authorization headers, or full
request payloads are stored in the intent.

### 5.3 Constraints and indexes

- Unique `document_id` and unique `object_key`.
- Unique `(tenant_id, knowledge_base_id, document_family_id, version)`.
- Partial unique index on `(tenant_id, knowledge_base_id, document_family_id)` while
  state is `reserved`, `object_verified`, `cleanup_pending`, or `manual_review`. This
  permits only one unresolved version operation for a family.
- Non-negative file size, attempt count, and failure count.
- `failure_count <= attempt_count`.
- Lease owner and expiry are either both null or both non-null.
- Terminal timestamp consistency for `referenced`, `cleaned`, and `manual_review`.
- A due-work index on `(next_attempt_at, created_at)` only for `reserved`,
  `object_verified`, and `cleanup_pending` intents.
- Tenant/creation and state/creation indexes for operations and audit queries.

The migration is additive. Existing documents are already referenced facts and require
no intent backfill.

## 6. Upload flows

### 6.1 Initial upload

1. Validate file name, media type, size, governance fields, and checksum using the
   existing rules.
2. In a short PostgreSQL transaction, re-check knowledge-base visibility and upload
   authority, generate the document, ingestion-job, and family IDs, build the immutable
   object key, insert a version-1 `reserved` intent, and commit.
3. Write the object without holding document or family locks. Use conditional-create
   semantics so an existing key is never overwritten.
4. Store the expected SHA-256 as namespaced object metadata. HEAD the object and require
   exact key ownership, content length, and checksum metadata before finalization.
5. In a new short PostgreSQL transaction, lock the intent, re-check knowledge-base and
   user preconditions, create the `Document`, `IngestionJob`, and ingestion outbox, and
   mark the intent `referenced` in the same commit.
6. Return the existing `UploadedDocumentResponse` with HTTP 201.

### 6.2 Version upload

1. The reservation transaction locks the current source document and family, verifies
   that the source is current and eligible, verifies that no active replacement document
   or unresolved family intent exists, computes the next version, inserts the intent, and
   commits.
2. The MinIO write and HEAD verification occur after the transaction releases all family
   locks.
3. The finalization transaction locks the intent and family and re-checks that the source
   is still current, not deleted, and eligible for replacement.
4. It creates the non-current candidate `Document`, ingestion job, and outbox and marks
   the intent `referenced` atomically.
5. Existing Worker behavior remains authoritative: the replacement becomes current only
   after chunks and vectors are durable.

Deleting the current document while its family has an unresolved object-write intent
returns the existing conflict-class HTTP response (409). No new public response schema is
introduced.

## 7. Object identity and safe storage operations

The API object-storage adapter gains a structured stat result containing existence,
content length, ETag, and normalized user metadata.

New objects carry a namespaced SHA-256 metadata field. The adapter must:

- use conditional creation and never overwrite a pre-existing key;
- wrap provider errors in safe internal exceptions without exposing endpoints or
  credentials;
- distinguish confirmed 404 from an unavailable or unauthorized HEAD;
- treat a size or checksum-metadata mismatch as an ownership conflict;
- confirm deletion with HEAD and require a confirmed 404 before recording `cleaned`.

If conditional creation is not supported by the configured S3-compatible server, startup
or the real integration gate must fail rather than silently falling back to overwrite.

## 8. Ambiguous outcomes

### 8.1 Intent reservation commit

The API does not write an object until the intent reservation can be read back from the
authoritative PostgreSQL connection. If reservation commit returns an error, the API uses
a new session to read the predetermined intent ID. An exact intent may proceed; absence
or unavailable readback returns a safe 503 without a MinIO write.

### 8.2 Object PUT

If PUT returns an error, the API performs HEAD:

- exact key, length, and checksum metadata: treat the write as successful;
- confirmed absence: return 503 and make the intent eligible for cleanup completion;
- unavailable or conflicting readback: return 503 and retain the intent for the
  Reconciler.

### 8.3 Final database commit

Any exception returned by `commit()` is an ambiguous outcome regardless of exception
class. The API rolls back the unusable session, opens a new authoritative session, and
reads the deterministic document, job, outbox, and intent IDs reserved before the object
write:

- every fact exists and exactly matches: repair the intent to `referenced` if needed and
  return the normal 201 response;
- no final business fact exists: return 503 and schedule cleanup after the safety grace;
- database readback is unavailable: return 503, retain the object, and let the Reconciler
  decide later;
- partial or conflicting facts: return 503 and set `manual_review` when a safe write is
  possible.

The current unconditional `_compensate_object_upload()` path is removed. A failure known
to occur before the final commit starts may set `cleanup_pending` immediately, but object
deletion still uses the same reference-first Reconciler logic.

## 9. Reconciler

Run a new independent process from the API image:

```text
python -m modules.document.object_write_reconciler
```

It is not attached to FastAPI lifespan. Multiple replicas cooperate through short
`FOR UPDATE SKIP LOCKED` claims and expiring leases. Object-store network calls occur
outside database row-lock transactions. Success/failure writeback checks lease ownership
and row count; a lost lease is logged and cannot mutate the intent.

For each due `reserved`, `object_verified`, or `cleanup_pending` intent:

1. Query the authoritative primary for the deterministic Document, Job, and outbox.
2. Exact complete facts: mark `referenced`; never delete the object.
3. Partial facts or mismatched key/checksum/family/version: mark `manual_review`; never
   delete the object.
4. No facts and grace not elapsed: reschedule without mutating the object.
5. No facts after grace: HEAD the object.
6. Confirmed absence: mark `cleaned`.
7. Exact intent-owned object: issue idempotent DELETE, then HEAD. Only confirmed 404 may
   mark `cleaned`.
8. Metadata conflict: mark `manual_review` without overwrite or deletion.
9. PostgreSQL or object-storage failure: store a sanitized error and apply bounded
   exponential backoff.

Repeated recovery failures eventually enter `manual_review`; the process never forces a
delete merely because a retry count was exhausted. `manual_review` also blocks a new
version intent for that family.

The default grace period is 600 seconds. The Reconciler must use the PostgreSQL primary;
a replica with possible lag cannot be used to prove absence.

## 10. HTTP behavior

Existing success behavior remains unchanged:

- `POST /api/v1/knowledge-bases/{knowledge_base_id}/documents` returns the existing 201
  payload.
- `POST /api/v1/documents/{document_id}/versions` returns the existing 201 payload.

An exact readback after an ambiguous commit also returns 201. Outcomes that cannot be
proved return a safe 503. Existing authorization, validation, not-found, and conflict
semantics remain. The operation ID stays internal and is correlated through the existing
trace ID and logs.

A client that receives 503 and immediately submits the same bytes again may create a
second valid intent because there is no public idempotency key. That is an explicitly
accepted residual risk for this P0.

## 11. Configuration and validation

Add bounded settings with safe defaults:

- `OBJECT_WRITE_RECONCILER_POLL_SECONDS`
- `OBJECT_WRITE_RECONCILER_BATCH_SIZE`
- `OBJECT_WRITE_RECONCILER_LEASE_SECONDS`
- `OBJECT_WRITE_RECONCILER_GRACE_SECONDS=600`
- `OBJECT_WRITE_RECONCILER_RETRY_BASE_SECONDS`
- `OBJECT_WRITE_RECONCILER_RETRY_MAX_SECONDS`
- `OBJECT_WRITE_RECONCILER_MAX_FAILURES`
- `OBJECT_STORAGE_OPERATION_TIMEOUT_SECONDS`
- `OBJECT_WRITE_RECONCILER_WRITEBACK_MARGIN_SECONDS`

Configuration validation requires the lease to cover the object operation timeout plus
writeback margin and requires retry base not to exceed retry max.

## 12. Observability and operator behavior

The database supports querying backlog, oldest unresolved age, state counts, failure
counts, and last safe error. Structured logs include only operation ID, tenant ID, state,
outcome, attempt, duration, and lost-lease status. They do not include content,
credentials, authorization data, or provider response bodies.

Operators may inspect `manual_review` intents and their exact object/document metadata.
No automatic or documented command deletes a conflicting object. An explicit future
operator command may resolve a reviewed intent, but that command is outside this P0.

The existing whole-prefix drift command remains read-only and is not called by the
Reconciler.

## 13. Testing strategy

Implementation follows TDD. Required coverage includes:

1. Initial and version upload create a terminal `referenced` intent together with the
   existing document/job/outbox facts.
2. No MinIO operation runs while document-family row locks are held.
3. PUT reports an error after persistence; exact HEAD readback permits finalization.
4. Crash after PUT and before finalization leaves a durable intent that is cleaned only
   after grace.
5. Final commit succeeds but the client receives an exception; exact independent
   readback reconstructs the normal 201 result and retains the object.
6. Commit outcome is unknown and PostgreSQL readback is unavailable; no delete call is
   made.
7. Partial or mismatched database facts enter `manual_review` without object mutation.
8. Key, size, or checksum conflicts are never overwritten or deleted.
9. DELETE ambiguity is resolved by HEAD; only confirmed absence completes cleanup.
10. Two Reconciler instances cannot own one live lease.
11. Lost-lease success or failure writeback cannot change state.
12. Two concurrent version reservations permit only one unresolved family intent.
13. Delete of a current document with an unresolved family intent returns 409.
14. Repeated failures back off and eventually enter `manual_review` without deletion.
15. Migration executes `upgrade -> downgrade -> upgrade` against real PostgreSQL.
16. Real MinIO verifies conditional creation, metadata HEAD, retained referenced objects,
    and confirmed orphan deletion.
17. The complete API integration runner remains zero-skip.
18. Existing Web, Worker, RAG, contracts, and Qdrant lifecycle gates remain unchanged.

Tests use barriers and deterministic fakes for commit acknowledgement loss, process-stop
boundaries, leases, and network outcomes. Real PostgreSQL and MinIO tests prove the
catalog constraints and provider semantics instead of relying only on mocks.

## 14. Deployment and rollback

Deployment order:

1. Apply additive migration `20260822_0012`.
2. Start the Reconciler. With no intents it remains idle.
3. Deploy the new API.
4. Observe backlog, oldest age, failure count, and `manual_review` count.
5. Run the existing drift command once in report-only mode for historical visibility; do
   not automatically delete historical objects.

Rollback order:

1. Stop the new API and Reconciler.
2. Restore the prior API.
3. Leave the additive table and enum in place.
4. Do not downgrade while any intent is unresolved.

The migration downgrade must fail closed when unresolved intents exist. It may remove the
new table and enum only when no unresolved state can be lost.

## 15. Acceptance criteria

The change is ready for integration only when:

- public successful upload/version behavior is unchanged;
- no production path unconditionally deletes an object after a database exception;
- every object mutation initiated by the new API has a prior durable intent;
- ambiguous commit and object outcomes have deterministic, tested readback behavior;
- a referenced document can never be selected by automatic intent cleanup;
- all Reconciler mutations are leased, idempotent, and safe under cancellation or process
  death;
- real PostgreSQL and MinIO integration gates pass with zero skips;
- the complete API, Worker, RAG, Web, contract, Compose, and Qdrant gates pass;
- worktree and isolated infrastructure cleanup checks are clean.
