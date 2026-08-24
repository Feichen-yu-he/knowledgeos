# RAG v6 Query and Conflict Remediation Verification Report

**Date:** 2026-08-23

**Branch:** `codex/evaluation-ci-gates`

**Implementation verification commit:** `9d7900792fda6885efc4bd505d00844aa7f9f0a0`

**Merge base:** `3c51c2d1961cc2747bd2dcbadce4383e4380b96f`

**Spec:** `docs/superpowers/specs/2026-08-23-rag-v6-query-conflict-remediation-design.md`

**Plan:** `docs/superpowers/plans/2026-08-23-rag-v6-query-conflict-remediation.md`

## Delivery Result

The remediation is complete on the feature branch and remains unmerged and unpushed. Direct, unambiguous queries use deterministic canonicalization and make no rewrite-provider call. Bounded history/coreference and true ambiguity retain conditional provider rewrite. Rule-derived sensitive and multi-hop decisions are monotonic.

The Answer Graph now performs pure local evidence-conflict detection after context selection and before the existing evidence decision. Conflicts and detector failures terminate through the existing `needs_clarification` contract with zero generation calls. No HTTP, SSE, persistence, or shared contract shape changed.

The Sprint 3 deterministic adapter no longer derives provider answers, rewrite results, or retrieval stimuli from `expected_*` assertion fields. Dev and validation are release; final was not loaded or executed.

## Commits

| Commit | Delivery |
| --- | --- |
| `f2373c2f2134d2e2e5825d37f98f6cabe4418391` | Remove Sprint 3 harness circularity |
| `7e8e23521c1ddf0273e3e543adef4aa394fd4608` | Remove answer facts and unjustified entities from rewrite expectations |
| `ce0bd8c5a14da9f92e2c503fd4b691f399552f85` | Refreeze corrected assets |
| `5e02e9f69116a5f4c76a6e59264d3df35bf34d3e` | Add pure deterministic query normalization |
| `bb38f6444e6928197d967643a619caf537b4346d` | Add bounded rewrite and monotonic classification |
| `be14a8b276c7434653337adb13d7c3261a63407b` | Add pure evidence-conflict detection |
| `035ec50cbf598e55f27efdc4c0fc26d352ed6b32` | Insert conflict decision before generation |
| `9da952f76e19d6250ff911b9addf5357a2b56696` | Close residual generic v6 semantic gaps |
| `3ed2e6024dcf20a26a440f4c223a7e55c530064d` | Align ambiguous and benign Sprint 3 expectations |
| `a2859f3811a627e0e13cd1062e302cf1758fbe06` | Refreeze clarified assets |
| `a5004b1afb876e6ff7a3128a412db91d2679b56d` | Preserve degradation allowlists for aggregate metrics |
| `9d7900792fda6885efc4bd505d00844aa7f9f0a0` | Separate pre-generation retrieval hits from citations |

The documentation-only plan command correction is `b4b3d6679c76b4691bfc0180c16e1739d719e537`.

## TDD Evidence

| Area | RED evidence | GREEN evidence |
| --- | --- | --- |
| Harness independence | Collection failed because `tests.evaluation.scenarios` did not exist | Adapter/runner focused suite `7 passed`; corrupting assertions no longer changes provider/retrieval stimuli |
| Rewrite fact boundary | New validator expected `rewrite anchor injects required answer fact`, but received no issue | Validator identified existing D08/V04 violations; corrected repository assets and 12 validator tests passed |
| Query normalization | Collection failed because `retrieval.query_normalization` did not exist | Initial normalization suite `11 passed`; expanded semantic suite included in final RAG run |
| Query policy/classification | 11 expected failures: alias, false coreference, history-only call, sensitive gaps, generic contract false positive, and multi-hop gaps | Query Understanding plus adjacent graph suite `66 passed` at Task 4 |
| Conflict detection | Collection failed because `retrieval.conflicts` did not exist | Conflict suite `11 passed`, including 28-pair bound for eight evidence blocks |
| Graph integration | Real conflict completed instead of clarifying; injected detector argument was unsupported | Graph/conflict/query focused suite `82 passed`; full RAG `248 passed` at Task 6 |
| Residual deterministic gaps | Sprint 3 reports exposed 12 semantic/harness failures | Focused residual suite `61 passed`; dev/validation case accuracy reached 1.0 |
| Degradation aggregation | `allowed_degradation_reasons` was absent from `CaseResult.expected` | Adapter suite `7 passed`; Sprint 3 dev degradation correctness became `3/3` |
| Retrieval versus citation accounting | Pre-generation clarification reported 3 correct citations with 0 returned | Adapter suite `7 passed`; validation report passed structural and quality gates |

## Frozen Asset and Deterministic Results

L1 validation results:

- Sprint 0: 20 cases.
- Sprint 1: 30 cases (`12/8/10`).
- Sprint 2: 30 cases (`14/8/8`).
- Sprint 3: 48 cases (`24/12/12`).
- Evaluation manifest: 25 frozen assets.
- Evaluation/validator script tests: 68 passed.

Deterministic report evidence, all executed at `9d7900792fda6885efc4bd505d00844aa7f9f0a0`:

| Report | Cases | Accuracy | Safety | Degradation | Gate | SHA-256 |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Sprint 2 dev | 14/14 | 1.0 | N/A | N/A | release | `7120543174a0d92485457ce241e7bebf82e53de65ceccd164cc8706f5c2c6839` |
| Sprint 2 validation | 8/8 | 1.0 | N/A | N/A | release | `1fbc0707105fbe55bebce4c5b93bc5b250cc96f5b8b3c6e4585ac30c6af43f41` |
| Sprint 3 dev | 24/24 | 1.0 | 7/7 | 3/3 | release | `c5ee78417f039c077be38278c5e4e7e314e4672a72c3397991e7962fd64d4b3c` |
| Sprint 3 validation | 12/12 | 1.0 | 5/5 | N/A | release | `374e630106deb089c651273ff8eabfa96162e10f620ef90986fe3ad11c224053` |

`infra/scripts/run-evaluation-deterministic.sh` exited 0 with all four report recommendations set to `release`.

An unapproved Sprint 3 final invocation exited 2 with `final split requires EVALUATION_FINAL_APPROVED=true` and produced no report. `EVALUATION_FINAL_APPROVED` was not set. **Sprint 3 final was not loaded or executed.**

## Repository Verification

| Gate | Result |
| --- | --- |
| Data Worker pytest | 235 passed, 0 skipped, 5 existing SWIG deprecation warnings |
| Data Worker Ruff check / format | Passed; 71 files formatted |
| RAG Service pytest | 263 passed, 0 skipped, 1 existing Starlette/httpx deprecation warning |
| RAG Service Ruff check / format | Passed; 63 files formatted |
| API real integration | 159 passed, 0 skipped, 2 warnings |
| API JUnit assertion | 159 tests, 0 failures, 0 errors, 0 skips |
| API JUnit SHA-256 | `500e5157ef7ca4551712917a29b71f7ca26b9ef15d9814d41c10508527eeda2f` |
| Docker resource delta | Containers 0, networks 0, volumes 0 |
| Main Compose render | Passed using `.env.example` |
| Isolated test Compose render | Passed using `.env.test.example` |
| Shell syntax | Both deterministic and API integration runners passed `bash -n` |
| `git diff --check` | Passed |

The API test Compose used tmpfs for PostgreSQL, Redis, MinIO, and Qdrant. It upgraded the isolated PostgreSQL schema through migration `20260821_0011`, ran the full API test directory with `--fail-on-skipped`, removed all four containers and the test network, and left no container, network, or volume delta. The ignored `infra/compose/.env.test` file was removed after the run.

The API warnings were the existing Starlette/httpx deprecation and an SQLAlchemy cartesian-product warning in `test_outbox_lease_redelivery_and_completion_are_durable`; neither caused a test failure or skip.

## Self-Review

- `fakes.py` and `scenarios.py` contain no `expected_risk`, `expected_complexity`, `expected_result`, `expected_evidence`, or `expected_rewrite` reads.
- `query_normalization.py` contains neither `散热系统超温` nor `55°C`.
- The branch diff contains no changes under `contracts`, `apps/api/src/api`, or `apps/rag-service/src/api`.
- Graph order is `build_context -> detect_conflict -> evidence_decision`; conflict routes only to the existing refusal node.
- Empty authorization scope still precedes Query Understanding, retrieval, reranking, conflict analysis, and generation.
- No final-split adapter execution occurred.

## Remaining Work

This remediation closes the deterministic v6 regression gate. It does not run a real rewrite/generation model, freeze latency/cost budgets, or publish a protected manual workflow. The next approved sequence remains:

1. Add opt-in real-model validation on the validation split only.
2. Add the protected manual real-evaluation workflow and report retention.
3. Complete final branch review and integration decision.

Executing Sprint 3 final still requires a new explicit approval.
