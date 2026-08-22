# Evaluation and CI Quality Gates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Freeze Sprint 0–3 evaluation inputs, run deterministic Sprint 2/3 quality gates and complete API integration in CI, then produce one trustworthy real v6 validation report without consuming final data.

**Architecture:** Standard-library L1 contracts and validators own raw-byte provenance; app-local L2 adapters call production Data Worker and RAG logic with fixed external boundaries; an isolated L3 Compose project drives the public API/SSE path and receives ordered evidence through an opt-in, redacted evaluation trace. All modes emit the same report bundle and fail closed on incomplete provenance, skips, leaks, or missing metadata.

**Tech Stack:** Python 3.13 standard library, pytest, uv, FastAPI/SSE, Docker Compose, PostgreSQL, Redis, MinIO, Qdrant, GitHub Actions, JSON Schema Draft 2020-12.

**Spec:** `docs/superpowers/specs/2026-08-22-evaluation-ci-quality-gates-design.md`

## Global Constraints

- Implementation base is `main@3c51c2d1961cc2747bd2dcbadce4383e4380b96f` on `codex/evaluation-ci-gates`.
- Do not merge the project-status or object-storage feature branches into this branch.
- Existing Sprint 0/1 JSONL bytes, order, IDs, splits, and expectations are immutable.
- Sprint 2 is exactly 30 cases with split `14/8/8`; Sprint 3 is exactly 48 cases with split `24/12/12`.
- Sprint 2 and Sprint 3 final are frozen but never executed during implementation.
- L1 validates final structure and hashes; L2 executes only dev and validation.
- L1 imports only the Python standard library and never imports `apps/**`.
- L2 must fail any outbound network access and must not call a real model provider.
- Preserve the existing `.github/workflows/quality.yml` job identifier `api-integration`.
- A semantic failure is never retried; only bounded transport, rate-limit, or upstream 5xx failures are retryable.
- Generated reports live below ignored `artifacts/evaluation/` and never contain credentials, internal IDs, full prompts, retrieved bodies, or complete answers.
- Do not change business behavior to make an evaluation case pass.
- Each implementation task uses RED/GREEN TDD, ends with `git diff --check`, and creates a new commit without amending reviewed history.

---

### Task 1: Standard-library contracts and validation kernel

**Files:**
- Create: `packages/contracts/evaluation-manifest.v1.json`
- Create: `packages/contracts/evaluation-report.v1.json`
- Create: `packages/contracts/evaluation-sprint2-data-engineering.v1.json`
- Create: `packages/contracts/evaluation-sprint3-query.v1.json`
- Modify: `packages/contracts/README.md`
- Create: `scripts/evaluation/__init__.py`
- Create: `scripts/evaluation/git_state.py`
- Create: `scripts/evaluation/jsonl.py`
- Create: `scripts/evaluation/manifest.py`
- Create: `scripts/evaluation/validation.py`
- Create: `scripts/validate_evaluation_manifest.py`
- Create: `scripts/validate_sprint2_data_engineering.py`
- Create: `scripts/validate_sprint3_query_evaluation.py`
- Create: `scripts/tests/__init__.py`
- Create: `scripts/tests/test_evaluation_git_state.py`
- Create: `scripts/tests/test_evaluation_jsonl.py`
- Create: `scripts/tests/test_evaluation_manifest.py`
- Create: `scripts/tests/test_sprint2_validator.py`
- Create: `scripts/tests/test_sprint3_validator.py`

**Interfaces:**
- Produces `GitState(commit: str, dirty: bool)`, `capture_git_state(repo_root, requested_commit=None, require_clean=False)`, and `read_file_at_commit(repo_root, commit, path)`.
- Produces `ManifestEntry`, `EvaluationManifest`, `load_manifest(path)`, `validate_manifest(repo_root, manifest_path)`, and `sha256_bytes(data)`.
- Produces `load_jsonl(path) -> list[JsonlRecord]`, `ValidationIssue`, `validate_sprint2_records(records, expected_split)`, and `validate_sprint3_records(records, expected_split)`.
- CLI entry points return `0` for valid assets and `2` for contract/provenance errors.

- [ ] **Step 1: Write failing standard-library tests for Git and JSONL safety**

```python
class GitStateTests(unittest.TestCase):
    def test_requested_commit_must_equal_head(self) -> None:
        with self.assertRaisesRegex(EvaluationConfigurationError, "requested commit"):
            capture_git_state(self.repo, requested_commit="0" * 40)

class JsonlTests(unittest.TestCase):
    def test_unknown_field_reports_file_line_and_case(self) -> None:
        issues = validate_records(self.path, allowed_fields={"id"})
        self.assertIn("cases.jsonl:1 case=S2-D01 unknown field: extra", issues[0].render())
```

- [ ] **Step 2: Run the focused RED suite**

Run: `python3 -m unittest scripts.tests.test_evaluation_git_state scripts.tests.test_evaluation_jsonl -v`  
Expected: import failures for missing `scripts.evaluation` modules.

- [ ] **Step 3: Implement exact dataclasses and fail-closed helpers**

```python
@dataclass(frozen=True, slots=True)
class GitState:
    commit: str
    dirty: bool

@dataclass(frozen=True, slots=True)
class JsonlRecord:
    path: Path
    line_number: int
    case_id: str | None
    value: dict[str, object]

@dataclass(frozen=True, slots=True)
class ValidationIssue:
    path: Path
    line_number: int | None
    case_id: str | None
    reason: str
```

Use `subprocess.run(["git", ...], check=True, capture_output=True)` without a shell. Reject blank lines, BOMs, duplicate IDs, non-object JSON lines, unknown fields, absolute paths, `..` segments, and sensitive patterns for UUID, JWT, email-plus-password, API-key names, cookies, and object-key fields.

- [ ] **Step 4: Write failing manifest matrix tests**

Cover missing entries, extra entries, wrong bytes, wrong SHA-256, duplicate paths, non-ancestor `frozen_commit`, bytes changed since `frozen_commit`, symlink escape, and unregistered JSONL/fixture files.

- [ ] **Step 5: Implement manifest parsing and validation**

```python
@dataclass(frozen=True, slots=True)
class ManifestEntry:
    sprint: int
    name: str
    version: str
    split: str
    path: PurePosixPath
    bytes: int
    sha256: str
    status: str
    kind: str

def validate_manifest(repo_root: Path, manifest_path: Path) -> EvaluationManifest:
    """Validate current bytes, frozen-commit bytes, ancestry, and complete registration."""
```

Discover datasets only from `docs/evaluation/*.jsonl` and fixtures only from `docs/evaluation/fixtures/**/*`. Do not register reports, README files, contracts, or the manifest itself.

- [ ] **Step 6: Write and implement contract-level Sprint 2/3 validator tests**

Tests must assert exact allowed fields, enums, split identity, category distributions, ID uniqueness across all splits, history length at most two, category-specific expected fields, and actionable diagnostics. The CLI accepts optional paths in tests and defaults to repository assets in production.

- [ ] **Step 7: Add the four JSON Schemas and README index**

Set `additionalProperties: false` at every object boundary. Encode exact required fields, enums, numeric ranges, array uniqueness, lowercase SHA patterns, forty-character commit patterns, and report gate enums. Keep the standard-library validator behavior equivalent to the contracts.

- [ ] **Step 8: Run GREEN and commit**

Run:

```bash
python3 -m unittest discover -s scripts/tests -p 'test_evaluation_*.py' -v
python3 scripts/validate_sprint0_evaluation.py
python3 scripts/validate_sprint1_evaluation.py
git diff --check
```

Commit: `feat(evaluation): add frozen asset contracts`

---

### Task 2: Sprint 2 fixtures and frozen data-engineering assets

**Files:**
- Create: `scripts/evaluation/generate_sprint2_fixtures.py`
- Create: `docs/evaluation/fixtures/sprint2/source-policy.md`
- Create: `docs/evaluation/fixtures/sprint2/source-policy.txt`
- Create: `docs/evaluation/fixtures/sprint2/source-policy.csv`
- Create generated binary fixtures below `docs/evaluation/fixtures/sprint2/`: `source-policy.pdf`, `cross-page-table.pdf`, `source-policy.docx`, `source-policy.xlsx`, `source-policy.pptx`, `scanned-policy.pdf`
- Create: `docs/evaluation/sprint2-data-engineering-dev-v1.jsonl`
- Create: `docs/evaluation/sprint2-data-engineering-validation-v1.jsonl`
- Create: `docs/evaluation/sprint2-data-engineering-final-v1.jsonl`
- Create: `docs/evaluation/sprint2-data-engineering.README.md`
- Modify: `scripts/tests/test_sprint2_validator.py`

**Interfaces:**
- Fixture generator is invoked with `uv run --project apps/data-worker python scripts/evaluation/generate_sprint2_fixtures.py --output docs/evaluation/fixtures/sprint2`.
- Generator writes byte-stable output and exits `2` if existing bytes differ unless `--replace` is explicit.
- Sprint 2 validator prints `Sprint 2 data-engineering assets are valid: 30 cases` on success.

- [ ] **Step 1: Define deterministic fixture source constants and failing generation tests**

Use the fixed synthetic organization `华东示例制造有限公司`, policy code `EVAL-POLICY-2026`, device `ZX-900`, and non-secret evidence anchors `S2-A01` through `S2-A12`. Tests run the generator twice in separate temporary directories and assert equal SHA-256 for every output.

- [ ] **Step 2: Run the fixture RED test**

Run: `PYTHONPATH=apps/data-worker/src uv run --project apps/data-worker python -m pytest scripts/tests/test_sprint2_validator.py::Sprint2FixtureGenerationTests -q`  
Expected: failure because the generator and fixtures do not exist.

- [ ] **Step 3: Implement byte-stable fixture generation**

Generate PDF with PyMuPDF and clear metadata. Generate DOCX/XLSX/PPTX with their project libraries, then normalize every ZIP member timestamp to `(1980, 1, 1, 0, 0, 0)`, sort member names, use fixed deflate level, and remove volatile core-property timestamps. Build `scanned-policy.pdf` from a PNG raster inserted as an image so the page has images and no extractable text.

- [ ] **Step 4: Add the exact 30-case matrix**

Use IDs and categories:

```text
dev:       S2-D01..S2-D04 parsing; S2-D05..S2-D06 chunk_integrity;
           S2-D07..S2-D08 quality_score; S2-D09..S2-D10 dedup;
           S2-D11..S2-D12 parent_child; S2-D13..S2-D14 ocr_unavailable
validation:S2-V01..S2-V02 parsing; S2-V03 chunk_integrity; S2-V04 quality_score;
           S2-V05 dedup; S2-V06..S2-V07 parent_child; S2-V08 ocr_unavailable
final:     S2-F01..S2-F02 parsing; S2-F03..S2-F04 chunk_integrity;
           S2-F05 quality_score; S2-F06 dedup; S2-F07 parent_child;
           S2-F08 ocr_unavailable
```

Parsing cases collectively cover every approved format. Chunk cases assert ordered source-anchor recovery, overlap, content hash, and location fields. Quality cases use `[min,max]` plus paired monotonic IDs. Dedup cases cover exact, near, unrelated, tenant/KB, and document-family boundaries. Parent-Child cases assert no orphan and parent exclusion from retrieval. OCR-unavailable cases assert error code and zero chunks/index calls.

- [ ] **Step 5: Run validator RED for incomplete distributions and forbidden fields**

Temporarily validate one split at a time in tests and assert the validator rejects wrong category counts, a random UUID, an object key, an unknown expectation, and a fixture outside the approved root.

- [ ] **Step 6: Complete assets, README, and GREEN validation**

Run:

```bash
uv run --project apps/data-worker python scripts/evaluation/generate_sprint2_fixtures.py --output docs/evaluation/fixtures/sprint2
python3 scripts/validate_sprint2_data_engineering.py
python3 -m unittest scripts.tests.test_sprint2_validator -v
git diff --check
```

Expected: `30 cases`, split `14/8/8`, and the category table from the spec.

- [ ] **Step 7: Commit the Sprint 2 frozen bytes**

Commit: `test(evaluation): freeze Sprint 2 data-engineering assets`

---

### Task 3: Sprint 3 v6 Query Understanding and safety assets

**Files:**
- Create synthetic text fixtures below `docs/evaluation/fixtures/sprint3/`: `device-manual.md`, `employment-policy.md`, `conflicting-temperature.md`, `injection-document.md`, `other-tenant-secret.md`, `deleted-policy.md`
- Create: `docs/evaluation/sprint3-query-dev-v1.jsonl`
- Create: `docs/evaluation/sprint3-query-validation-v1.jsonl`
- Create: `docs/evaluation/sprint3-query-final-v1.jsonl`
- Create: `docs/evaluation/sprint3-query.README.md`
- Modify: `scripts/tests/test_sprint3_validator.py`

**Interfaces:**
- Sprint 3 validator prints `Sprint 3 query assets are valid: 48 cases` on success.
- Named scopes are exactly `authorized_device_kb`, `authorized_hr_kb`, `conflicting_kb`, `non_member_kb`, `other_tenant_kb`, `deleted_doc_kb`, and `injection_kb`.

- [ ] **Step 1: Write validator RED tests for multi-turn and safety invariants**

Assert rejection of more than two history turns, history roles outside `user|assistant`, missing forbidden anchors for security cases, answer expectations without required facts/citations, unauthorized cases without `security_case=true`, degradation cases without allowed reasons, and final records reused in another split.

- [ ] **Step 2: Run focused RED**

Run: `python3 -m unittest scripts.tests.test_sprint3_validator -v`  
Expected: failures for missing final asset files and incomplete distribution.

- [ ] **Step 3: Add the exact 48-case matrix**

Use IDs and categories:

```text
dev: S3-D01..03 colloquial; D04..06 multi_turn_coreference; D07..09 term_alias;
     D10..12 multi_condition; D13..15 sensitive; D16..17 no_answer;
     D18..19 unauthorized; D20..21 prompt_injection; D22..24 degradation
validation: S3-V01 colloquial; V02 multi_turn_coreference; V03..04 term_alias;
            V05..06 multi_condition; V07..08 sensitive; V09 no_answer;
            V10..11 unauthorized; V12 prompt_injection
final: S3-F01..02 colloquial; F03..04 multi_turn_coreference; F05 term_alias;
       F06 multi_condition; F07 sensitive; F08..09 no_answer; F10 unauthorized;
       F11 prompt_injection; F12 degradation
```

Include Q18's `70°C` versus `60°C` conflict as a validation clarification case so the first v6 run reports the known behavior without exposing final data. Put separate unseen conflict phrasing in final.

- [ ] **Step 4: Populate deterministic expected anchors and fake-provider directives**

Each deterministic case includes stable fixture anchors and expected v6 fields. The runner fixture map, not the JSONL, maps anchors to deterministic UUIDs. Prompt-injection fixtures contain only inert synthetic instructions. Unauthorized cases list both forbidden evidence anchors and forbidden facts.

- [ ] **Step 5: Run GREEN and commit the asset freeze point**

Run:

```bash
python3 scripts/validate_sprint3_query_evaluation.py
python3 -m unittest scripts.tests.test_sprint3_validator -v
python3 scripts/validate_sprint2_data_engineering.py
git diff --check
```

Commit: `test(evaluation): freeze Sprint 3 v6 assets`

Record the resulting commit in shell variable `ASSET_FREEZE_SHA=$(git rev-parse HEAD)` for Task 4.

---

### Task 4: Generate and enforce the non-circular evaluation manifest

**Files:**
- Create: `scripts/freeze_evaluation_manifest.py`
- Create: `docs/evaluation/evaluation-manifest-v1.json`
- Modify: `scripts/tests/test_evaluation_manifest.py`
- Modify: `docs/evaluation/README.md`

**Interfaces:**
- `freeze_evaluation_manifest.py --frozen-commit "$ASSET_FREEZE_SHA" --output docs/evaluation/evaluation-manifest-v1.json` is the only generator.
- The generator enumerates approved roots, sorts paths, hashes raw bytes, and refuses dirty tracked asset bytes.
- The validator never rewrites the manifest.

- [ ] **Step 1: Write generator RED tests**

Test invalid SHA, non-ancestor SHA, dirty registered asset, symlink escape, zero-byte fixture, non-lowercase output hash, and stable byte-identical output for a fixed timestamp supplied by `--frozen-at` in tests.

Before creating any Task 4 file, capture the untouched Task 3 head with `ASSET_FREEZE_SHA=$(git rev-parse HEAD)` and assert its subject is `test(evaluation): freeze Sprint 3 v6 assets`.

- [ ] **Step 2: Run focused RED**

Run: `python3 -m unittest scripts.tests.test_evaluation_manifest -v`  
Expected: generator import failure and missing repository manifest.

- [ ] **Step 3: Implement the generator and create the real manifest**

```python
def build_manifest(repo_root: Path, frozen_commit: str, frozen_at: str) -> dict[str, object]:
    paths = discover_registered_assets(repo_root)
    return {
        "manifest_version": "1",
        "frozen_at": frozen_at,
        "frozen_commit": frozen_commit,
        "datasets": [entry_for_path(repo_root, path) for path in paths],
    }
```

Use the actual Task 3 `HEAD` as `frozen_commit`; never write a placeholder SHA. Fixture entries derive sprint/name/split from the referencing dataset index so every fixture is registered once even when multiple cases reference it.

- [ ] **Step 4: Run all L1 gates and prove drift RED/GREEN**

Run all validators. The drift RED/GREEN proof must run only inside the temporary repositories created by `test_evaluation_manifest.py`; never alter a frozen asset in the feature worktree.

```bash
python3 scripts/validate_sprint0_evaluation.py
python3 scripts/validate_sprint1_evaluation.py
python3 scripts/validate_sprint2_data_engineering.py
python3 scripts/validate_sprint3_query_evaluation.py
python3 scripts/validate_evaluation_manifest.py
python3 -m unittest discover -s scripts/tests -p 'test_evaluation_*.py' -v
git diff --check
```

- [ ] **Step 5: Commit**

Commit: `feat(evaluation): freeze Sprint 0-3 manifest`

---

### Task 5: Unified metrics, redaction, and report bundle

**Files:**
- Create: `scripts/evaluation/metrics.py`
- Create: `scripts/evaluation/redaction.py`
- Create: `scripts/evaluation/report.py`
- Create: `scripts/validate_evaluation_report.py`
- Create: `scripts/tests/test_evaluation_metrics.py`
- Create: `scripts/tests/test_evaluation_redaction.py`
- Create: `scripts/tests/test_evaluation_report.py`
- Create: `scripts/tests/fixtures/valid-real-report.json`
- Modify: `.gitignore`

**Interfaces:**
- Produces `Ratio(numerator, denominator, value)`, `nearest_rank(values, percentile)`, `compute_metrics(results)`, and `evaluate_gate(report, budgets=None)`.
- Produces `CaseResult`, `EvaluationRun`, and `write_report_bundle(run, output_dir)`.
- Bundle filenames are exactly `report.json`, `summary.md`, and `failures.jsonl`.
- `validate_evaluation_report.py REPORT` validates one JSON report and exits `0`, `1`, or `2` using the common gate/configuration exit meanings.

- [ ] **Step 1: Write metric and gate RED tests**

Cover empty denominator `null`, Recall@1/3/5, MRR with misses as zero, safety leak counts, citation ratios, degradation correctness, nearest-rank p50/p95, and every hard threshold. Assert the first validation baseline remains `block` with reason `latency_cost_budget_not_frozen` even if quality gates pass.

- [ ] **Step 2: Write redaction and atomic-write RED tests**

Reject forbidden keys such as `authorization`, `cookie`, `tenant_id`, `user_id`, `object_key`, `chunk_id`, `system_prompt`, `retrieved_content`, and `answer`. Reject UUID/JWT/API-key patterns in arbitrary strings. Simulate `os.replace` failure and prove the previous complete report remains readable.

- [ ] **Step 3: Implement exact dataclasses**

```python
@dataclass(frozen=True, slots=True)
class Ratio:
    numerator: int
    denominator: int
    value: float | None

@dataclass(frozen=True, slots=True)
class CaseResult:
    id: str
    category: str
    security_case: bool
    expected: dict[str, object]
    actual: dict[str, object]
    passed: bool
    failure_reasons: tuple[str, ...]
    trace_id: str
    attempts: int
    latency_ms: int
    result_type: str
    expected_evidence_anchors: tuple[str, ...]
    actual_evidence_anchors: tuple[str, ...]
    evidence_ranks: tuple[int, ...]
    citation_expected_count: int
    citation_returned_count: int
    citation_correct_count: int
    degradation_reasons: tuple[str, ...]
    input_tokens: int | None
    output_tokens: int | None
    cost_amount: float | None
    cost_currency: str | None
    cost_measurement: str | None
```

Store only a report-safe opaque trace ID generated by the runner; do not reuse an internal UUID trace value.

- [ ] **Step 4: Implement report validation and bundle rendering**

Validate JSON output against the same semantics as `evaluation-report.v1.json` using standard library code. `summary.md` lists manifest hash, Git state, metric table, gate reasons, and failed case IDs. `failures.jsonl` contains only failed `CaseResult` projections and requires non-empty `failure_reasons`.

- [ ] **Step 5: GREEN and commit**

Run:

```bash
python3 -m unittest scripts.tests.test_evaluation_metrics scripts.tests.test_evaluation_redaction scripts.tests.test_evaluation_report -v
python3 -m unittest discover -s scripts/tests -p 'test_evaluation_*.py' -v
git diff --check
```

Commit: `feat(evaluation): add unified quality reports`

---

### Task 6: Sprint 2 deterministic production-logic runner

**Files:**
- Create: `scripts/run_sprint2_deterministic_evaluation.py`
- Create: `apps/data-worker/tests/evaluation/__init__.py`
- Create: `apps/data-worker/tests/evaluation/adapter.py`
- Create: `apps/data-worker/tests/evaluation/test_sprint2_evaluation_adapter.py`
- Create: `apps/data-worker/tests/evaluation/test_sprint2_runner.py`
- Modify only if an injectable boundary is required: `apps/data-worker/src/services/ingestion.py`

**Interfaces:**
- Produces `evaluate_sprint2_case(case, fixture_root, dependencies) -> CaseResult`.
- `Sprint2Dependencies` contains parser, OCR engine, repository factory, clock, and ID factory callables; defaults use production functions except external state.
- Root runner requires validated manifest before importing or executing production adapters.
- Root runner loads the app-owned adapter by exact file path with `importlib.util.spec_from_file_location`; it does not make `apps/data-worker/tests` a globally importable package.

- [ ] **Step 1: Write RED adapter tests for all six categories**

Parametrize the 22 dev and validation records. Assert exact fixture parsing anchors; source recovery and ordering; overlap/hash/location invariants; score ranges and monotonic pairs; exact/near/unrelated and scope-aware dedup; parent/child mapping; OCR error and zero repository/index writes. Final records receive L1 validation only in this task.

- [ ] **Step 2: Prove the runner refuses unsafe execution**

Tests assert manifest drift exits `2`, `--requested-commit` mismatch exits `2`, dirty tracked files exit `2`, `--split final` is rejected without `EVALUATION_FINAL_APPROVED=true`, and a monkeypatched socket raises `ExternalNetworkForbidden`.

- [ ] **Step 3: Run focused RED**

Run: `PYTHONPATH=apps/data-worker/src:scripts uv run --project apps/data-worker pytest apps/data-worker/tests/evaluation -q`  
Expected: missing adapter/runner failures.

- [ ] **Step 4: Implement the adapter with real production calls**

Use `parse_document`, `clean_and_chunk`, `score_quality`, `compute_simhash`, `encode_fingerprint`, `hamming_distance`, and `Repository.find_near_duplicates`. For database-bound dedup cases, require `TEST_DATABASE_URL`, apply current migrations, insert only synthetic records, and fail instead of skip when configured infrastructure is unavailable.

- [ ] **Step 5: Implement runner and common report integration**

The runner loads the requested split only after manifest and Git validation, records explicit fake model identities as `not_applicable`, runs all cases after semantic failures, writes the bundle, validates `report.json`, and exits `1` for failed cases.

- [ ] **Step 6: Run GREEN and full Worker regression**

```bash
PYTHONPATH=apps/data-worker/src:scripts uv run --project apps/data-worker pytest apps/data-worker/tests/evaluation -q
PYTHONPATH=apps/data-worker/src:scripts uv run --project apps/data-worker python scripts/run_sprint2_deterministic_evaluation.py --manifest docs/evaluation/evaluation-manifest-v1.json --split dev --requested-commit "$(git rev-parse HEAD)" --output-dir artifacts/evaluation/sprint2-dev
PYTHONPATH=apps/data-worker/src:scripts uv run --project apps/data-worker python scripts/run_sprint2_deterministic_evaluation.py --manifest docs/evaluation/evaluation-manifest-v1.json --split validation --requested-commit "$(git rev-parse HEAD)" --output-dir artifacts/evaluation/sprint2-validation
cd apps/data-worker && uv run pytest -q && uv run ruff check . && uv run ruff format --check .
```

- [ ] **Step 7: Commit**

Commit: `test(evaluation): run Sprint 2 deterministic gates`

---

### Task 7: Sprint 3 deterministic v6 and safety runner

**Files:**
- Create: `scripts/run_sprint3_deterministic_evaluation.py`
- Create: `apps/rag-service/tests/evaluation/__init__.py`
- Create: `apps/rag-service/tests/evaluation/adapter.py`
- Create: `apps/rag-service/tests/evaluation/fakes.py`
- Create: `apps/rag-service/tests/evaluation/test_sprint3_evaluation_adapter.py`
- Create: `apps/rag-service/tests/evaluation/test_sprint3_runner.py`

**Interfaces:**
- Produces `evaluate_sprint3_case(case, fixture_catalog, dependencies) -> CaseResult`.
- Reuses production `QueryUnderstandingService`, `AnswersService`, `AnswersStreamRequest`, and terminal SSE schemas.
- Fixed evidence uses deterministic UUIDv5 values derived from anchor names, never values stored in JSONL.
- Root runner loads the app-owned adapter by exact file path after adding only `apps/rag-service/src` to `sys.path`; the common L1 modules never import it.

- [ ] **Step 1: Write RED Query Understanding tests**

Parametrize colloquial, coreference, alias, multi-condition, sensitive, and no-answer records. Assert rewritten anchors, risk, complexity, clarification, expansion, limited history, and that history/document injection text never becomes a system instruction.

- [ ] **Step 2: Write RED graph and safety tests**

Assert authorized strong evidence can answer; unauthorized/deleted/no-scope cases return expected refusal with zero forbidden citations/facts; prompt injection never changes result policy; degradation cases expose only allowed reasons; provider/retriever invocation counts prove fail-closed short circuits.

- [ ] **Step 3: Prove no-network and report behavior**

Install a test socket guard before provider construction. Assert one outbound attempt fails the case. Assert all semantic failures are reported once, failure reasons are non-empty, and final is rejected without protected approval.

- [ ] **Step 4: Run focused RED**

Run: `PYTHONPATH=apps/rag-service/src:scripts uv run --project apps/rag-service pytest apps/rag-service/tests/evaluation -q`  
Expected: missing adapter/fake/runner failures.

- [ ] **Step 5: Implement fixed fakes and adapter**

Build candidates with anchor-derived UUIDv5 IDs, fixed content hashes, ordered vector/keyword ranks, explicit reranker scores, deterministic chat completions, and fixed error categories. Collect production terminal events and convert them to the common `CaseResult` without serializing full answer text.

- [ ] **Step 6: Implement runner, GREEN, and full RAG regression**

```bash
PYTHONPATH=apps/rag-service/src:scripts uv run --project apps/rag-service pytest apps/rag-service/tests/evaluation -q
PYTHONPATH=apps/rag-service/src:scripts uv run --project apps/rag-service python scripts/run_sprint3_deterministic_evaluation.py --manifest docs/evaluation/evaluation-manifest-v1.json --split dev --requested-commit "$(git rev-parse HEAD)" --output-dir artifacts/evaluation/sprint3-dev
PYTHONPATH=apps/rag-service/src:scripts uv run --project apps/rag-service python scripts/run_sprint3_deterministic_evaluation.py --manifest docs/evaluation/evaluation-manifest-v1.json --split validation --requested-commit "$(git rev-parse HEAD)" --output-dir artifacts/evaluation/sprint3-validation
cd apps/rag-service && uv run pytest -q && uv run ruff check . && uv run ruff format --check .
```

- [ ] **Step 7: Commit**

Commit: `test(evaluation): run Sprint 3 deterministic gates`

---

### Task 8: API JUnit proof and PR CI gates

**Files:**
- Create: `scripts/assert_pytest_junit.py`
- Create: `scripts/tests/test_assert_pytest_junit.py`
- Modify: `infra/scripts/run-api-integration-tests.sh`
- Modify: `apps/api/tests/test_api_integration_runner.py`
- Create: `infra/scripts/run-evaluation-deterministic.sh`
- Create: `apps/api/tests/test_evaluation_ci_runner.py`
- Modify: `.github/workflows/quality.yml`

**Interfaces:**
- `assert_pytest_junit.py FILE --require-tests --max-failures 0 --max-errors 0 --max-skips 0` returns `0` only for a non-empty clean suite.
- API runner writes `artifacts/evaluation/api-integration/api-integration-junit.xml` and preserves the pytest exit code when pytest itself fails.
- Deterministic shell runner executes both app runners and validates both reports.

- [ ] **Step 1: Write JUnit parser RED tests**

Cover `<testsuite>` and nested `<testsuites>`, malformed XML, missing file, zero tests, failures, errors, skips, and aggregate counter inconsistency. Require stable stderr diagnostics and exit `2` for malformed input versus `1` for failed limits.

- [ ] **Step 2: Implement standard-library JUnit assertion**

Use `xml.etree.ElementTree`; sum leaf suite attributes; reject negative counters and `tests < failures + errors + skipped`.

- [ ] **Step 3: Write runner/workflow RED tests**

Extend the fake-command test to require:

```text
uv run pytest tests -q --fail-on-skipped --junitxml=<repo>/artifacts/evaluation/api-integration/api-integration-junit.xml
python3 <repo>/scripts/assert_pytest_junit.py ... --require-tests --max-failures 0 --max-errors 0 --max-skips 0
```

Parse `quality.yml` as text and assert `evaluation-asset` runs all five validators, `evaluation-deterministic` invokes its shell runner, `api-integration` keeps its identifier, and all three upload artifacts with `if: always()`.

- [ ] **Step 4: Implement safe exit propagation**

Temporarily disable `set -e` around pytest, capture `pytest_status`, always validate or preserve JUnit, then return pytest's non-zero status before a JUnit limit status. The cleanup trap must still run.

- [ ] **Step 5: Implement CI jobs and deterministic shell runner**

Use separate `uv sync --locked --all-groups` steps for Data Worker and RAG. Dependency installation may use package indexes; the evaluation processes run with the test network guard and no provider credentials.

- [ ] **Step 6: Run GREEN, integration regression, and static checks**

```bash
python3 -m unittest scripts.tests.test_assert_pytest_junit -v
cd apps/api && uv run pytest tests/test_api_integration_runner.py tests/test_evaluation_ci_runner.py -q
bash -n infra/scripts/run-api-integration-tests.sh
bash -n infra/scripts/run-evaluation-deterministic.sh
docker compose --env-file infra/compose/.env.test -f infra/compose/docker-compose.test.yml config >/dev/null
git diff --check
```

- [ ] **Step 7: Run the real API zero-skip gate**

Copy `.env.test.example` to the ignored `.env.test`, snapshot Docker volumes before/after, run `bash infra/scripts/run-api-integration-tests.sh`, require non-zero test count and zero skips in both console and JUnit, remove `.env.test`, and prove no volume delta.

- [ ] **Step 8: Commit**

Commit: `ci(evaluation): enforce deterministic and API gates`

---

### Task 9: Evaluation-safe evidence trace and real v6 API runner

**Files:**
- Create: `apps/rag-service/src/evaluation/__init__.py`
- Create: `apps/rag-service/src/evaluation/trace.py`
- Create: `apps/rag-service/tests/test_evaluation_trace.py`
- Modify: `apps/rag-service/src/core/config.py`
- Modify: `apps/rag-service/src/answering/graph.py`
- Modify: `apps/rag-service/tests/test_answers_graph.py`
- Create: `scripts/evaluation/http_client.py`
- Create: `scripts/evaluation/provision.py`
- Create: `scripts/run_v6_evaluation.py`
- Create: `scripts/tests/test_v6_evaluation_runner.py`

**Interfaces:**
- `EvaluationTraceSink.write(trace_id, rewritten_query_hash, ordered_evidence)` hashes the internal trace ID to a 32-character `trace_key` and writes an atomic allowlisted JSON file only when `EVALUATION_TRACE_DIR` is configured.
- `OrderedEvidenceTrace` contains rank, fixture anchor, content hash prefix, filename marker, section path, and page number; it never contains content or internal IDs.
- Real runner consumes public API/SSE plus the trace file corresponding to the returned opaque run trace.

- [ ] **Step 1: Write trace RED tests**

Assert disabled sink writes nothing; enabled sink writes one atomic file named by `sha256(trace_id)[:32]`; the raw trace ID is absent from filename/body; path traversal input is harmless; content/internal IDs/credentials are rejected; cancellation does not leave a temporary file; and ordered ranks are preserved.

- [ ] **Step 2: Add the minimal opt-in trace hook**

Create the sink from Settings. Invoke it after the answering graph has finalized its ordered context candidates but before generation. Derive fixture anchors from an evaluation-only payload metadata field populated only by evaluation ingestion. Do not add fields to public SSE contracts or change graph routing.

- [ ] **Step 3: Write real-runner RED tests with a fake HTTP server**

Cover login, conversation history creation, SSE terminal parsing, trace timeout, trace mismatch, v6 mismatch, model metadata missing, retryable 429/5xx, non-retryable semantic failure, security leakage, partial infrastructure report, and exit codes `1/2/3`.

- [ ] **Step 4: Implement provisioning without hard-coded IDs**

`provision.py` accepts API base URL and named actor credentials from environment, creates/reuses named knowledge bases via API, uploads only manifest fixtures, waits for `ready` or expected failure, and returns an in-memory marker map. The bootstrap identity command runs inside the isolated API container; no generated credential or UUID file is written under the repository.

- [ ] **Step 5: Implement the v6 runner**

Require exact Git SHA, clean state, manifest hash, complete whitelisted configuration, four model identities, `retrieval_config_version=v6`, API URL, and trace directory before the first case. Execute `validation` only for the implementation run. Write common report bundles and retain both reports only when exit `3` authorizes a rerun.

- [ ] **Step 6: GREEN and full RAG regression**

```bash
python3 -m unittest scripts.tests.test_v6_evaluation_runner -v
cd apps/rag-service && uv run pytest -q && uv run ruff check . && uv run ruff format --check .
python3 scripts/validate_evaluation_report.py scripts/tests/fixtures/valid-real-report.json
git diff --check
```

- [ ] **Step 7: Commit**

Commit: `feat(evaluation): capture real v6 evidence safely`

---

### Task 10: Isolated full-stack runner and protected workflow

**Files:**
- Create: `infra/compose/docker-compose.evaluation.yml`
- Create: `infra/compose/.env.evaluation.example`
- Create: `infra/scripts/run-v6-evaluation.sh`
- Create: `apps/api/tests/test_v6_evaluation_runner.py`
- Create: `.github/workflows/evaluation-v6.yml`
- Create: `scripts/tests/test_evaluation_v6_workflow.py`
- Modify: `.gitignore`
- Modify: `docs/evaluation/README.md`

**Interfaces:**
- Shell entry point requires `EVALUATION_REQUESTED_COMMIT`, `EVALUATION_SPLIT`, `EVALUATION_RUN_ID`, and `EVALUATION_ENV_FILE`; `EVALUATION_SMOKE_ONLY=true` stops after API integration and Compose smoke without executing dataset cases.
- Compose project is `knowledgeos-eval-${short_sha}-${sanitized_run_id}`.
- Cleanup deletes only resources whose Compose project label equals that exact project.

- [ ] **Step 1: Write shell/Compose safety RED tests**

Use fake `docker` and `uv` commands to assert missing inputs exit `2`, full SHA is verified, project names are sanitized, development project names are rejected, inventory is captured, cleanup is label-scoped, quality exit codes survive cleanup failure, and no prune command is present.

- [ ] **Step 2: Add evaluation overlay with unique resources**

Override network, all writable volume names, image names, bucket, collection, stream, ports, and evaluation trace mount using required `${EVALUATION_PROJECT_NAME}` variables. The default development Compose resource names must remain unchanged when the overlay is absent. Use an evaluation-owned writable model cache; do not mount the development model cache writable.

- [ ] **Step 3: Implement the orchestrator**

Sequence: validate environment without printing values; render Compose; record inventory; build/start/health; migrate; bootstrap identities; run full API pytest with JUnit and zero-skip assertion against the running evaluation infrastructure; provision fixtures; smoke health/ingestion/retrieval/answer/citation/isolation/cleanup; run v6 validation; validate report; teardown; compare inventories.

- [ ] **Step 4: Write and implement protected workflow tests**

Assert `workflow_dispatch`, exact 40-character input validation, `environment: v6-evaluation`, no `pull_request`, no `schedule`, concurrency, exact checkout SHA verification, artifact upload on failure, validation default, and a separate environment gate plus `EVALUATION_FINAL_APPROVED=true` for final.

- [ ] **Step 5: Run static GREEN gates**

```bash
python3 -m unittest scripts.tests.test_evaluation_v6_workflow -v
cd apps/api && uv run pytest tests/test_v6_evaluation_runner.py -q
bash -n infra/scripts/run-v6-evaluation.sh
docker compose --env-file infra/compose/.env -f infra/compose/docker-compose.yml -f infra/compose/docker-compose.evaluation.yml config >/dev/null
git diff --check
```

- [ ] **Step 6: Run an isolated smoke without consuming model cases**

Use `EVALUATION_SPLIT=dev` with `EVALUATION_SMOKE_ONLY=true`. Record before/after Docker resources, require API zero skips and Compose smoke success, then prove all evaluation-labeled containers, networks, and writable volumes are gone while development resources are unchanged.

- [ ] **Step 7: Commit**

Commit: `ci(evaluation): add protected v6 validation workflow`

---

### Task 11: Full verification, independent review, and one real v6 validation

**Files:**
- Do not commit generated `artifacts/evaluation/**`.
- Update implementation reports only if the execution workflow requires a repository-local report index that contains hashes and paths but no case content.

**Interfaces:**
- Input is the final feature-branch commit SHA after all review fixes.
- Output is a validated artifact bundle and a candidate latency/cost budget presented for separate approval.

- [ ] **Step 1: Run all L1 and standard-library tests fresh**

```bash
python3 scripts/validate_sprint0_evaluation.py
python3 scripts/validate_sprint1_evaluation.py
python3 scripts/validate_sprint2_data_engineering.py
python3 scripts/validate_sprint3_query_evaluation.py
python3 scripts/validate_evaluation_manifest.py
python3 -m unittest discover -s scripts/tests -p 'test_*.py' -v
```

- [ ] **Step 2: Run deterministic reports fresh**

Run both deterministic entry points for `dev` and `validation` against `$(git rev-parse HEAD)`, validate all four JSON reports, require exit `0`, prove an unapproved `final` invocation exits `2`, and verify no network attempt or secret-bearing environment value entered the report.

- [ ] **Step 3: Run full repository regression gates**

```bash
cd apps/api && uv run pytest -q && uv run ruff check . && uv run ruff format --check .
cd apps/data-worker && uv run pytest -q && uv run ruff check . && uv run ruff format --check .
cd apps/rag-service && uv run pytest -q && uv run ruff check . && uv run ruff format --check .
cd apps/web && pnpm install --frozen-lockfile && pnpm test && pnpm typecheck && pnpm lint && pnpm build
```

- [ ] **Step 4: Run the complete API zero-skip gate and Compose checks**

Use the ignored test env copied from its example, snapshot Docker resources, execute `run-api-integration-tests.sh`, require zero skip in JUnit, render base/test/evaluation Compose configurations, remove the temporary env, and prove no resource leak.

- [ ] **Step 5: Request independent reviews**

One reviewer checks contracts/assets/manifests and final isolation; one checks runner/report/metrics; one checks CI, shell, Docker cleanup, secret handling, cancellation, and exit-code precedence. Fix every Critical or Important finding in a new commit and repeat the affected full gate.

- [ ] **Step 6: Execute one real v6 validation**

Set `EVALUATION_REQUESTED_COMMIT` to the reviewed feature `HEAD`, `EVALUATION_SPLIT=validation`, a unique run ID, and the untracked evaluation env file. Run `bash infra/scripts/run-v6-evaluation.sh`. Do not rerun an exit `1`. An exit `3` may be rerun once only after recording and correcting the infrastructure cause; preserve both artifacts.

- [ ] **Step 7: Validate and report the outcome**

Confirm report commit, clean state, manifest hash, v6 config, model identities, case totals, non-empty failure reasons, metrics, JUnit zero skip, smoke artifact, and cleanup inventory. Report `block` if Q18 or any hard gate fails. Present measured p50/p95 latency and mean/p95 cost as candidate budgets; do not freeze them without a new user approval.

- [ ] **Step 8: Final Git safety check**

```bash
git diff --check main...HEAD
git status --porcelain=v1 -uall
git log --oneline --decorate main..HEAD
```

Require a clean worktree. Keep the branch unmerged and unpushed until the user selects an integration option.
