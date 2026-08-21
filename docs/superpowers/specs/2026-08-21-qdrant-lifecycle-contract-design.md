# Qdrant Collection Lifecycle Contract

**Status:** Approved scheme A, ready for implementation planning
**Date:** 2026-08-21
**Scope:** Data Worker Qdrant initialization, validation, rebuild, alias switching, rollback, and Compose configuration

## Problem

The runtime name `knowledgeos-bge-m3-current` is intended to be a logical Alias, but the current Worker treats an unresolved Alias as a physical Collection and may create it. Rebuild code makes the opposite assumption and treats the same name as an Alias. Alias lookup failures also fall back silently, so a Qdrant connection or authorization failure can be mistaken for a missing Alias.

Embedding upgrades have a second consistency risk: rebuild uses the new Embedder but copies `embedding_model_version` from old Chunk metadata. RAG filters every vector query by the configured embedding version, so an Alias target, vector contents, and payload version that disagree can produce zero recall.

## Goals

- Give Alias and physical Collection names one unambiguous meaning.
- Initialize a fresh Qdrant volume without ever creating a physical `current` Collection.
- Validate existing installations and fail closed on ambiguous, missing, or incompatible state.
- Rebuild a new model version without mutating the live Collection.
- Switch and roll back the Alias only after deterministic target validation and readback.
- Keep the previous physical Collection available during the observation period.
- Make the payload model version authoritative for the rebuild being executed.

## Non-goals

- Automatically delete, rename, or migrate an existing physical Collection named `knowledgeos-bge-m3-current`.
- Make Compose environment changes and Qdrant Alias changes cross-system atomic.
- Delete old physical Collections after a successful rollout.
- Change public HTTP, ingestion-event, RAG SSE, or contracts files.
- Add a second Qdrant initialization implementation in shell or a Compose `curl` container.

## Naming and Configuration Contract

The deployment supplies three values to `model-init` and `data-worker`:

```text
QDRANT_COLLECTION_NAME=knowledgeos-bge-m3-current
QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME=knowledgeos-bge-m3-v1
EMBEDDING_MODEL_VERSION=bge-m3-v1
```

The Worker validates all of the following before contacting Qdrant:

```text
QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME
    == "knowledgeos-" + EMBEDDING_MODEL_VERSION
QDRANT_COLLECTION_NAME
    != QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME
```

Both names must use the `knowledgeos-` prefix. The default logical name becomes `knowledgeos-bge-m3-current`; the default expected physical name is `knowledgeos-bge-m3-v1`.

RAG continues to receive only the logical Alias and `EMBEDDING_MODEL_VERSION`. Normal Worker writes and RAG reads always address the Alias. Rebuild, snapshot, validation, and cleanup tools address physical Collection names.

## Ownership and Components

### Shared lifecycle inspector

Data Worker owns one shared Qdrant lifecycle component used by startup and rebuild. It reads the Alias catalog and physical Collection catalog separately and returns explicit state; no exception is converted into “Alias absent.” It validates:

- the logical name is not also a physical Collection;
- the Alias exists when validation-only mode is used;
- the Alias target exists and equals the configured expected physical name;
- the target has exactly one 1024-dimensional cosine vector;
- when the Collection is non-empty, every point has `embedding_model_version` equal to the configured version.

Catalog, schema, count, or Alias read failures become `ProcessingError` and stop startup.

### Platform initialization

`platform-init` remains the only process allowed to create initial Qdrant state:

- Fresh Qdrant: create the expected physical v1 Collection, validate it, create the logical Alias, and read back the mapping.
- Existing expected physical v1 without Alias: validate schema and payload version, create only the Alias, and read it back. Existing points are not rewritten.
- Existing correct Alias: perform validation only and succeed idempotently.
- Any conflicting state: fail without deleting, renaming, or creating a physical Collection under the logical name.

Model and reranker warmup still precede Qdrant initialization.

### Ordinary Worker and Git import

Ordinary Worker startup and Git import use validation-only mode. They never create a Collection or Alias and never guess a missing target. Validation completes before PostgreSQL/Redis consumption begins.

## State Matrix

| Existing state | Required behavior |
| --- | --- |
| No physical Collection and no Alias | `platform-init` creates expected physical v1, then Alias; ordinary startup fails |
| Expected physical v1 exists, Alias absent | `platform-init` validates v1 and adds Alias; ordinary startup fails |
| Alias points to expected physical v1 | Validate schema and payload version; succeed idempotently |
| Alias points to another physical version | Fail because Compose version and Alias target disagree |
| Alias target is absent | Fail closed |
| Logical Alias name exists as a physical Collection | Report explicit conflict; never delete or migrate it automatically |
| Alias catalog request fails | Fail closed; do not treat the Alias as a physical name |
| Target schema is incompatible | Fail closed |
| Non-empty target contains another payload version | Fail closed |

## Rebuild Contract

Rebuild accepts only the configured expected physical Collection as its destination and refuses to overwrite an existing Collection. It creates a 1024-dimensional cosine Collection, embeds every current ready retrieval Chunk with the configured Embedder, and writes payloads with the configured `embedding_model_name` and `embedding_model_version`, regardless of the old Chunk metadata.

After upsert, rebuild validates both:

- total point count equals the number of rebuilt retrieval Chunks;
- filtered point count for the configured model version equals the total point count.

An empty rebuild may be produced only when the source dataset is genuinely empty. It is not sufficient evidence for switching away from a non-empty live Collection.

## Alias Switch and Rollback

Switching uses this sequence:

1. Read and validate the current Alias mapping.
2. Confirm the target is the configured expected physical Collection.
3. Validate target existence, vector schema, total count, and payload-version count.
4. If the current target is non-empty, reject an empty target.
5. Submit one Qdrant Alias update request containing delete-old and create-new operations.
6. Read the Alias catalog back and require the requested final mapping.

Qdrant provides atomicity only for the Alias update request. A client timeout or exception triggers readback: the operation is accepted only if the requested mapping is observed; otherwise it fails and reports the observed state. No code claims atomicity with Compose environment variables.

Rollback uses the same switch path after operators restore the v1 version and expected-physical configuration. This makes `current: v2 -> v1` subject to the same target and payload checks as an upgrade.

## Maintenance Fence

Embedding upgrades are performed with business traffic and ingestion stopped:

1. Record the current Alias target and snapshot the old physical Collection.
2. Rebuild v2 with a v2-only environment while the live Alias remains on v1.
3. Validate v2 counts and payload version.
4. Persist v2 deployment configuration.
5. Atomically switch the Alias to v2 and read it back.
6. Run `platform-init` with v2 configuration; do not start services if it fails.
7. Start RAG, Worker, API, then run retrieval smoke tests.
8. Keep v1 through the observation period.

Rollback stops services, restores v1 configuration, switches the Alias back to v1, runs `platform-init`, and only then restarts traffic. Qdrant snapshots do not replace the separate Alias-mapping record.

## Error Handling

- All lifecycle errors use stable Worker `ProcessingError` categories and safe messages.
- Alias and physical-name conflicts include the conflicting logical name but no credentials.
- Qdrant transport and authorization errors preserve their cause internally while exposing a safe initialization or rebuild error.
- Alias update failures never trigger Collection deletion.
- A readback that observes the requested target is treated as success after an ambiguous client error; any other observed state is failure.

## Compose Changes

`model-init` and `data-worker` receive `QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME` with default `knowledgeos-bge-m3-v1`. Both continue to receive the logical `QDRANT_COLLECTION_NAME` and `EMBEDDING_MODEL_VERSION`. RAG continues to use the logical Alias.

No new init container is added. Existing Qdrant volumes are not deleted. A physical `current` conflict requires an explicit operator migration outside automatic startup.

## Test Strategy

Unit and contract tests cover:

- Settings name/version consistency and Alias/physical inequality;
- fresh initialization creates physical v1 before Alias;
- existing v1 data receives only the missing Alias;
- correct Alias is idempotent;
- ordinary Worker refuses missing Alias before Redis setup;
- Alias lookup failure, missing target, wrong target, incompatible schema, and physical `current` conflict all fail closed;
- non-empty Collections require all points to match the configured payload version;
- v2 rebuild forces v2 payload metadata and verifies both counts;
- switch rejects missing, incompatible, wrong-version, and improperly empty targets;
- switch request failure keeps the old Alias authoritative;
- timeout/exception readback recognizes the actual final mapping;
- v2-to-v1 rollback works after restoring v1 Settings;
- Compose passes the three approved lifecycle values to both Worker lifecycle services.

After unit suites pass, an ephemeral Docker Qdrant test validates catalog behavior, initial Alias creation, target switching, and rollback without touching development volumes. Full API zero-skip remains a separate gate and has already passed on the pre-change baseline.

## Acceptance Criteria

- No normal path can create a physical Collection named `knowledgeos-bge-m3-current`.
- Fresh and existing-v1 initialization match the state matrix.
- Worker and RAG agree on Alias and embedding payload version.
- Rebuilt v2 points are all labeled v2.
- Alias switches are prevalidated, atomic within Qdrant, and read back.
- Old physical Collections remain available for rollback.
- Worker full tests, Ruff, Compose parsing, and ephemeral Qdrant lifecycle tests pass.
