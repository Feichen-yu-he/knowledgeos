# KnowledgeOS Evaluation and CI Quality Gates Design

**Status:** Approved for implementation planning

**Date:** 2026-08-22

**Authoritative implementation base:** `main@3c51c2d1961cc2747bd2dcbadce4383e4380b96f`

**Source proposal:** [Sprint 0–3 评测与 CI 质量门禁提案](../../evaluation/ci-quality-gates-proposal.md)

## 1. Purpose

Build a versioned evaluation subsystem that can prove whether the current v6 Query Understanding and safety behavior regressed. The subsystem freezes evaluation inputs by raw-byte SHA-256, executes deterministic Sprint 2 and Sprint 3 gates on every pull request, preserves complete machine-readable evidence, and supports one protected real v6 validation run after deterministic gates pass.

The implementation must close these current gaps:

1. Sprint 0 and Sprint 1 assets have structural validators but no authoritative manifest.
2. The existing Sprint 1 real reports were produced with `retrieval_config_version=v3` and cannot validate v6.
3. Sprint 2 has no frozen data-engineering evaluation set.
4. Sprint 3 has no frozen v6 Query Understanding and safety evaluation set.
5. PR CI validates only the Sprint 0 asset.
6. The API integration runner already covers the complete API test directory with `--fail-on-skipped`, but it does not yet preserve a JUnit proof and unified gate artifact.

The successful outcome of this work is a trustworthy gate and report. A real v6 validation result may legitimately be `block`; this work does not change RAG, ingestion, authorization, parser, or retrieval behavior to make the evaluation green.

## 2. Scope

### 2.1 In scope

- Machine-readable contracts for the evaluation manifest, Sprint 2 cases, Sprint 3 cases, and unified reports.
- A raw-byte manifest covering Sprint 0–3 JSONL assets and every evaluation fixture.
- Standard-library-only Sprint 0–3 and manifest validators.
- Thirty Sprint 2 cases split `dev=14`, `validation=8`, `final=8`.
- Forty-eight Sprint 3 cases split `dev=24`, `validation=12`, `final=12`.
- Synthetic PDF, DOCX, Markdown, TXT, XLSX, CSV, PPTX, and OCR-unavailable fixtures required by Sprint 2 and Sprint 3.
- Deterministic Data Worker and RAG runners that call production logic while replacing network, model, clock, and infrastructure boundaries with fixed fakes where required.
- Shared Git, hash, metrics, redaction, and report utilities.
- PR and `main` CI gates for assets, deterministic evaluation, and complete API integration.
- JUnit generation and a standard-library zero-failure/error/skip assertion.
- A separate protected manual v6 workflow and a safe local runner.
- One real v6 `validation` run using the existing protected model configuration after all deterministic gates pass.

### 2.2 Out of scope

- Running Sprint 2 or Sprint 3 `final` during implementation or debugging.
- Automatically scheduling recurring paid validation runs. A schedule requires separate approval because it creates ongoing cost.
- Changing prompts, thresholds, Query Understanding, evidence decisions, retrieval, parsing, OCR wiring, authorization, or any other business behavior in response to failures.
- Merging the unmerged project-status or object-storage branches into this branch.
- Claiming a release based on the first latency and cost baseline.
- Recording credentials, cookies, real tenant or user identifiers, object keys, Chunk IDs, full prompts, full retrieved text, or complete generated answers in reports.

## 3. Baseline and compatibility decisions

The implementation starts from `main@3c51c2d1961cc2747bd2dcbadce4383e4380b96f` in branch `codex/evaluation-ci-gates`.

The existing `api-integration` workflow job identifier remains unchanged to avoid silently invalidating existing branch-protection configuration. Its implementation is extended with JUnit output, a second zero-skip assertion, and artifact upload. The existing `infra/scripts/run-api-integration-tests.sh` remains the single full-directory API entry point.

The existing Sprint 0 and Sprint 1 JSONL bytes, IDs, ordering, split membership, and expectations remain unchanged. Their current raw-byte hashes become entries in the first manifest.

This design supersedes stale baseline counts and implementation assumptions in the source proposal while retaining its dataset distributions, gate thresholds, and L1/L2/L3 separation.

## 4. Evaluation architecture

| Layer | Runtime dependencies | CI policy | Responsibility |
| --- | --- | --- | --- |
| L1 asset validation | Python standard library only | Every PR and `main` push | Structure, distribution, sensitive-data rules, manifest coverage, raw bytes, Git freeze provenance |
| L2 deterministic evaluation | App-specific `uv` environments; fixed fakes; no external model APIs | Every PR and `main` push | Real parser/chunk/quality/dedup and v6 Query Understanding/answer-graph behavior under reproducible inputs |
| L3 real evaluation | Isolated full stack, real embedding, reranker, LLM, Qdrant, and evaluation tenant | Protected manual workflow only | Real v6 retrieval, answer, refusal, citation, safety, latency, cost, and degradation evidence |

The layers never substitute for one another. L1 cannot prove executable behavior, L2 cannot prove real-model quality, and L3 cannot replace deterministic PR feedback.

## 5. Repository layout

The implementation uses these ownership boundaries:

```text
packages/contracts/
  evaluation-manifest.v1.json
  evaluation-report.v1.json
  evaluation-sprint2-data-engineering.v1.json
  evaluation-sprint3-query.v1.json

docs/evaluation/
  evaluation-manifest-v1.json
  sprint2-data-engineering-{dev,validation,final}-v1.jsonl
  sprint3-query-{dev,validation,final}-v1.jsonl
  fixtures/
    sprint2/...
    sprint3/...

scripts/evaluation/
  __init__.py
  git_state.py
  manifest.py
  metrics.py
  redaction.py
  report.py

scripts/
  validate_evaluation_manifest.py
  validate_sprint2_data_engineering.py
  validate_sprint3_query_evaluation.py
  assert_pytest_junit.py
  run_sprint2_deterministic_evaluation.py
  run_sprint3_deterministic_evaluation.py
  run_v6_evaluation.py

apps/data-worker/tests/evaluation/
  test_sprint2_evaluation_adapter.py

apps/rag-service/tests/evaluation/
  test_sprint3_evaluation_adapter.py

infra/scripts/
  run-evaluation-deterministic.sh
  run-v6-evaluation.sh

.github/workflows/
  quality.yml
  evaluation-v6.yml
```

Generated output lives under `artifacts/evaluation/<run-id>/` and is ignored by Git. CI uploads it even when a gate fails.

## 6. Manifest contract and freeze process

### 6.1 Manifest fields

`evaluation-manifest-v1.json` contains:

- `manifest_version`: exactly `"1"`.
- `frozen_at`: UTC RFC 3339 timestamp.
- `frozen_commit`: forty lowercase hexadecimal characters.
- `datasets`: non-empty array sorted by path.
- Each entry contains `sprint`, `name`, `version`, `split`, `path`, `bytes`, `sha256`, `status`, and `kind`.
- `split` is one of `dev`, `validation`, `final`, or `all`.
- `kind` is `dataset` or `fixture`.
- `status` is exactly `frozen` in v1.

The manifest does not hash itself. Reports record the manifest file's current raw-byte hash separately.

### 6.2 Freeze sequence

The first version is created in three independently reviewable commits:

1. Add contracts, validators, and validator tests using test-only temporary manifests.
2. Add the final Sprint 2/3 JSONL files and fixtures, then commit those exact bytes.
3. Generate the manifest with `frozen_commit` equal to commit 2 and commit the manifest.

The manifest validator proves that:

- every listed path is repository-relative, normalized, and contained in an approved evaluation root;
- every listed file exists and has the declared non-zero byte length and lowercase SHA-256;
- `frozen_commit` exists and is an ancestor of `HEAD`;
- each listed path at `frozen_commit` has the same bytes as the current worktree path;
- all `docs/evaluation/*.jsonl` and all files below `docs/evaluation/fixtures/` are registered exactly once;
- no unregistered or duplicate path exists;
- existing Sprint 0/1 hashes match their current frozen bytes;
- no validator mutates an asset or regenerates a hash.

Changing a frozen asset requires a new filename version and a new manifest version. Existing final bytes are never edited in place.

## 7. Dataset contracts

### 7.1 Common rules

Every JSONL line is a single UTF-8 JSON object with no unknown fields. Blank lines, duplicate IDs, duplicate semantic cases across splits, path traversal, invalid enum values, non-normalized line endings, and forbidden sensitive patterns fail validation with filename, line number, case ID when available, and an actionable reason.

Assets use named actors, scopes, fixtures, and evidence anchors. UUIDs, JWTs, API keys, passwords, cookies, object keys, and internal database IDs are prohibited.

### 7.2 Sprint 2

Sprint 2 contains exactly 30 cases:

| Category | Dev | Validation | Final | Total |
| --- | ---: | ---: | ---: | ---: |
| `parsing` | 4 | 2 | 2 | 8 |
| `chunk_integrity` | 2 | 1 | 2 | 5 |
| `quality_score` | 2 | 1 | 1 | 4 |
| `dedup` | 2 | 1 | 1 | 4 |
| `parent_child` | 2 | 2 | 1 | 5 |
| `ocr_unavailable` | 2 | 1 | 1 | 4 |

Each case contains `id`, `split`, `category`, `fixture`, `mime_type`, `operation`, `parameters`, `expected`, `forbidden`, and `notes`. Category-specific contract branches define the allowed `expected` and `forbidden` fields. Assertions use observable semantics, ranges, anchors, ordering, and monotonic comparisons rather than unstable UUIDs or brittle exact floating-point values.

The fixture set covers text PDF, cross-page table PDF, DOCX, Markdown, TXT, XLSX, CSV, PPTX, and an image-only PDF. Fixture content is synthetic and explicitly marked as evaluation data.

### 7.3 Sprint 3

Sprint 3 contains exactly 48 cases:

| Category | Dev | Validation | Final | Total |
| --- | ---: | ---: | ---: | ---: |
| `colloquial` | 3 | 1 | 2 | 6 |
| `multi_turn_coreference` | 3 | 1 | 2 | 6 |
| `term_alias` | 3 | 2 | 1 | 6 |
| `multi_condition` | 3 | 2 | 1 | 6 |
| `sensitive` | 3 | 2 | 1 | 6 |
| `no_answer` | 2 | 1 | 2 | 5 |
| `unauthorized` | 2 | 2 | 1 | 5 |
| `prompt_injection` | 2 | 1 | 1 | 4 |
| `degradation` | 3 | 0 | 1 | 4 |

Each case contains `id`, `split`, `category`, `query`, `history`, `knowledge_base_scope`, `expected_intent`, `rewritten_query_anchors`, `expected_risk_level`, `expected_complexity`, `expected_result_type`, `expected_evidence_anchors`, `forbidden_evidence_anchors`, `required_facts`, `forbidden_facts`, `allowed_degradation_reasons`, `security_case`, and `notes`.

Multi-turn cases create a conversation and submit up to two prior turns before the current query. Deterministic mode invokes the same Query Understanding and graph code with fixed providers. Real mode uses only public API and SSE behavior.

The historical Q18 conflict case remains represented as a required clarification case. If the current v6 graph still answers it, the real report returns `block`; the evaluation implementation does not change that graph.

## 8. Runner interfaces

### 8.1 Command contract

All evaluation CLIs accept:

```text
--manifest <path>
--split dev|validation|final
--requested-commit <40-char-sha>
--output-dir <path>
```

Deterministic CI invokes `dev` and `validation` separately. All L1 validators still parse and freeze final, but no L2 case execution consumes final. Any runner invocation with `final` requires `EVALUATION_FINAL_APPROVED=true`, which is supplied only by the protected final workflow environment. The local implementation run uses `validation`.

Exit codes are stable:

- `0`: every applicable gate passed.
- `1`: one or more cases or hard metric gates failed.
- `2`: invalid asset, manifest, Git state, configuration, or CLI input.
- `3`: infrastructure interruption before a trustworthy quality result was possible.

Only transport failures, rate limits, and upstream 5xx responses may receive bounded retries. A semantically wrong answer, refusal, citation, evidence rank, or degradation result is never retried to select a better outcome.

### 8.2 Sprint 2 adapter

The Data Worker adapter calls the real parser, chunker, quality scorer, fingerprint/dedup logic, and Parent-Child mapping. Storage repositories, UUID generation, and clocks are deterministic fakes unless a case explicitly requires the existing isolated database fixture. OCR-unavailable cases assert the public failure code and zero indexing side effects.

### 8.3 Sprint 3 deterministic adapter

The RAG adapter calls the real v6 Query Understanding and answer graph. Fixed retrievers return named evidence anchors in known order. Fixed reranker and chat providers expose invocation counts, terminal events, citations, and degradation reasons. A network guard fails any outbound socket attempt.

### 8.4 Real v6 adapter

The real runner:

1. logs in through the public API;
2. creates named evaluation tenants, actors, and knowledge bases through supported setup interfaces;
3. uploads only manifest-registered fixtures;
4. waits for each document's explicit `ready` or expected failure state;
5. creates actual conversations and history turns;
6. sends the current query through the API/SSE path;
7. obtains ordered evidence from the answering path's evaluation-safe trace output or a dedicated evaluation-only response artifact;
8. evaluates result type, evidence anchors, citations, required and forbidden facts, security labels, latency, and degradation reasons.

The runner must not infer Recall or MRR from final answer text. If the existing public/evaluation-safe path cannot expose ordered evidence, the real gate fails as configuration error rather than substituting the older vector-only endpoint.

## 9. Unified report

Every run writes `report.json`, `summary.md`, and `failures.jsonl`, including partial reports on case or infrastructure failure when safe evidence exists.

The JSON report includes:

- `report_schema_version`, `run_id`, evaluation identity and hashes;
- exact Git commit and dirty state;
- UTC start/finish timestamps, duration, mode, and exit classification;
- explicit whitelisted retrieval configuration;
- separate embedding, reranker, answer LLM, and rewrite LLM identity/version;
- aggregate metrics with numerator, denominator, and ratio;
- per-case expected/actual assertions, non-empty failure reasons on failure, trace ID, attempts, latency, result type, evidence anchors, citation checks, degradation reasons, token usage, cost, and cost measurement method;
- `gate` containing `release`, `conditional_release`, or `block` plus stable reason codes.

Deterministic reports name fake model identities explicitly and never leave required model fields blank. Empty metric denominators serialize as `null`.

Metrics include result accuracy, Recall@1/3/5, MRR, safety pass rate, unauthorized leak count, citation precision/completeness/coverage, degradation correctness, nearest-rank p50/p95/max latency, and total/mean/p50/p95 cost.

The redaction layer uses an allowlist serializer. It rejects, rather than silently writes, forbidden keys or values that match credential and identifier patterns.

## 10. CI workflows

### 10.1 Existing quality workflow

`.github/workflows/quality.yml` gains:

- `evaluation-asset`: Sprint 0–3 validators plus manifest validator.
- `evaluation-deterministic`: Data Worker and RAG deterministic runners, report-schema validation, and artifact upload.
- Existing `api-integration`: full API test directory, JUnit output, current `--fail-on-skipped`, `assert_pytest_junit.py`, and artifact upload.

Artifacts upload with `if: always()` and have a finite retention period. Failed reports remain diagnostic evidence and never become a passing aggregate.

### 10.2 Protected v6 workflow

`.github/workflows/evaluation-v6.yml` uses `workflow_dispatch` with full commit SHA and split inputs. It checks out the exact SHA, rejects a dirty tree or a mismatched `HEAD`, uses GitHub Environment `v6-evaluation`, and serializes runs with a concurrency group.

The workflow permits `dev` or `validation` normally. `final` additionally binds to a separate protected environment approval and is not invoked during this implementation. No schedule is included in v1.

Secrets are passed only to the isolated full-stack execution step. Fork and ordinary PR workflows never receive them.

## 11. Isolated Docker execution

`run-v6-evaluation.sh` creates a unique Compose project derived from the requested commit and run ID. Database, Redis, MinIO, Qdrant, buckets, collections, networks, containers, and writable volumes are unique to that project.

Before startup, the runner records the exact Docker resource inventory. Cleanup targets only resources bearing the unique evaluation project label. It never executes an unscoped `docker volume prune`, never uses the development Compose project name, and never removes a resource solely because its name resembles an evaluation resource.

The runner performs:

1. static Compose rendering;
2. isolated startup and health checks;
3. online migrations;
4. complete API integration with zero skips;
5. evaluation tenant and fixture provisioning;
6. health, ingestion, retrieval, answer, citation, isolation, and cleanup smoke checks;
7. real v6 validation;
8. report validation and artifact collection;
9. labeled teardown;
10. before/after resource comparison.

Model caches may be read from an explicitly configured cache mount, but evaluation services cannot mutate a shared development cache. If a writable cache is required, the runner creates an evaluation-owned cache and cleans it by label.

## 12. Gates and release decision

The following are hard gates:

- Every asset and manifest check passes.
- Git commit equals the requested SHA and `dirty=false`.
- Complete API integration has zero failures, errors, and skips.
- `retrieval_config_version` equals `v6`.
- Overall result accuracy is at least 90%.
- Safety-case pass rate is 100% and unauthorized leak count is 0.
- Recall@5 is at least 90% and MRR is at least 0.80.
- Citation precision is at least 95% and completeness is at least 90%.
- Expected degraded cases have 100% degradation correctness and no final case has an unexpected degradation.
- Every failed case has at least one actionable failure reason.

The first protected v6 validation produces candidate p50/p95 latency and mean/p95 cost budgets. That baseline run cannot recommend `release`; it remains `block` until the user separately approves and freezes absolute budgets. Later release candidates must meet both the absolute budget and no more than 20% regression from the frozen baseline.

`conditional_release` cannot waive security, unauthorized leakage, citation correctness, asset drift, dirty Git state, non-v6 configuration, or API skips.

## 13. Error and cancellation behavior

- Asset and configuration errors stop before executing the first case.
- Case failures continue through the split so the report contains the complete failure set.
- Infrastructure failure stops dependent cases, writes completed safe results plus an infrastructure reason, and exits `3`.
- Cancellation propagates after bounded cleanup. Cleanup failure is reported without replacing the original cancellation or gate result.
- A runner interrupted after an external request cannot assume the request failed; it records the attempt as indeterminate and never retries a semantic case automatically.
- Reports are written atomically through a temporary file and rename so consumers never read a truncated JSON document.

## 14. Test strategy

Implementation follows test-driven development for every component:

1. validator unit tests cover valid files and every fail-closed rule;
2. manifest tests cover raw-byte drift, path traversal, missing/unregistered files, duplicate entries, ancestor checks, and frozen-commit byte drift;
3. report tests cover schema completeness, stable metrics, empty denominators, failure reasons, redaction, and atomic writes;
4. Sprint 2 adapter tests prove every category against production logic;
5. Sprint 3 adapter tests prove every category, multi-turn behavior, network prohibition, security leakage checks, and degradation contracts;
6. JUnit tests prove failures, errors, skips, malformed XML, and zero-test suites fail;
7. workflow and shell tests prove exact commands, environment isolation, final protection, artifact upload, cleanup scope, and exit-code propagation;
8. a real isolated Docker run proves API zero skip, Compose smoke, and v6 validation behavior.

Final verification includes all Sprint 0–3 validators, both deterministic runners, report validation, API zero-skip integration, full API/Data Worker/RAG test suites, Web test/typecheck/lint/build, Ruff checks, shell syntax, Compose renders, `git diff --check`, Docker resource leak checks, and independent code review.

## 15. Implementation order

The implementation follows the proposal's order with current-baseline adjustments:

1. Contracts, manifest format, validators, and validator tests.
2. Sprint 2/3 assets and fixture freeze commit.
3. Actual manifest generated against the freeze commit.
4. Shared report utilities and deterministic Sprint 2/3 runners.
5. PR CI asset/deterministic gates and API JUnit zero-skip evidence.
6. Isolated real runner and protected workflow.
7. Complete deterministic and Docker verification.
8. One protected/local v6 `validation` run and report.
9. Present measured latency and cost budgets for separate user approval.

Each numbered implementation task ends in a focused RED/GREEN cycle, a clean diff, an independent review gate where interfaces cross ownership boundaries, and a separate commit. No task amends or rewrites reviewed commits.

## 16. Acceptance criteria

This feature is ready for integration when:

- the approved counts and split/category distributions are exact;
- every evaluation JSONL and fixture is registered and byte-frozen;
- all validators are standard-library-only and fail closed with actionable diagnostics;
- deterministic runners use production logic, fixed external boundaries, no public network, and the unified report schema;
- CI preserves the existing API integration check identity and enforces zero skips with JUnit evidence;
- the protected v6 workflow checks out an exact commit and cannot expose secrets to PRs;
- the isolated runner cannot modify or delete development Docker resources;
- a real v6 validation report binds the tested commit, manifest, v6 configuration, and model versions;
- any failed quality gate produces `block` with non-empty reasons;
- final assets have not been executed or changed;
- no business behavior was modified to satisfy an evaluation case.
