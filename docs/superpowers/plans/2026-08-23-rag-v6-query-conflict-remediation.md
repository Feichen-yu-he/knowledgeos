# RAG v6 Query and Conflict Remediation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the Sprint 3 v6 deterministic regressions with independently testable query normalization, monotonic classification, and evidence-conflict handling while making the evaluation harness non-circular.

**Architecture:** Direct queries first pass through a pure deterministic normalizer and rule classifiers; the rewrite provider is called only for bounded history/coreference or unresolved ambiguity. A pure conflict detector examines the bounded post-context evidence set before the existing evidence decision, while the evaluation adapter uses immutable stimulus scenarios that are independent of `expected_*` assertions.

**Tech Stack:** Python 3.13, Pydantic v2, pytest/pytest-asyncio, LangGraph, Ruff, JSONL evaluation assets, SHA-256 manifest validation, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-08-23-rag-v6-query-conflict-remediation-design.md`

## Global Constraints

- Preserve `retrieval_config_version=v6` and the public SSE v2/HTTP contracts.
- Do not add an LLM call to every request; direct unambiguous queries must make zero provider complete calls.
- LLM rewrite is allowed only for bounded recent-history coreference or deterministic `ambiguous=True`.
- Rule-derived `sensitive`, `multi-hop`, and `needs_clarification` values are monotonic and cannot be downgraded by provider output.
- Normalization may add canonical intent terms but must not inject answer facts such as `散热系统超温` or `55°C`.
- Authorization remains the first graph decision and empty scope must short-circuit all later services.
- Conflicts terminate through the existing `needs_clarification`; do not add a terminal event or response field.
- Sprint 3 final receives L1 validation only and must never be loaded or executed during implementation.
- Sprint 0 and Sprint 1 asset bytes are immutable.
- Asset corrections and manifest regeneration use new commits; do not amend or rewrite history.
- Every semantic rule needs positive and negative tests and cannot exist only to satisfy a named evaluation case.
- Run commands from the worktree root unless the command explicitly supplies `--project`.

## File and Responsibility Map

- `apps/rag-service/src/retrieval/query_normalization.py`: pure ordered canonicalization and deterministic ambiguity result.
- `apps/rag-service/src/retrieval/query_understanding.py`: bounded provider policy plus risk/complexity/clarification monotonic merge.
- `apps/rag-service/src/retrieval/conflicts.py`: pure extraction and comparison of evidence claims.
- `apps/rag-service/src/answering/graph.py`: graph placement, exception boundary, and existing-terminal routing.
- `apps/rag-service/tests/evaluation/scenarios.py`: immutable provider, answer, and retrieval stimuli independent of assertions.
- `apps/rag-service/tests/evaluation/fakes.py`: scripted dependencies consuming only scenario objects.
- `apps/rag-service/tests/evaluation/adapter.py`: selects scenarios, runs production services, and compares actual output with asset expectations.
- `docs/evaluation/sprint3-query-*-v1.jsonl`: corrected expectations only; final remains unexecuted.
- `docs/evaluation/evaluation-manifest-v1.json`: byte length and SHA-256 freeze for the corrected assets.

---

### Task 1: Remove Sprint 3 Harness Circularity

**Files:**
- Create: `apps/rag-service/tests/evaluation/scenarios.py`
- Modify: `apps/rag-service/tests/evaluation/fakes.py`
- Modify: `apps/rag-service/tests/evaluation/adapter.py`
- Modify: `apps/rag-service/tests/evaluation/test_sprint3_evaluation_adapter.py`

**Interfaces:**
- Produces `RewriteScenario`, `AnswerScenario`, `RetrievalScenario`, and `Sprint3Scenario` frozen dataclasses.
- Produces `scenario_for(case_id: str) -> Sprint3Scenario`; unknown IDs raise `KeyError` rather than deriving stimuli from assertions.
- Changes `FixedProvider.configure` to `configure(*, rewrite: RewriteScenario | None, answer: AnswerScenario) -> None`.
- Adds read-only `FixedProvider.scripted_rewrite: RewriteScenario | None` so non-circularity tests can compare configured stimuli without reading private state.
- Changes evidence construction to consume `RetrievalScenario.anchors`; `expected_evidence_anchors` remains assertion-only.

- [ ] **Step 1: Write RED tests proving stimuli do not follow expectations**

Add tests that deep-copy one real case, corrupt only `rewritten_query_anchors`, `expected_risk_level`, `expected_complexity`, and `expected_evidence_anchors`, then assert provider output and retriever contents are unchanged while `CaseResult.passed` becomes false:

```python
@pytest.mark.asyncio
async def test_wrong_expectations_fail_without_changing_stimuli() -> None:
    case = deepcopy(next(item for item in cases() if item["id"] == "S3-D01"))
    catalog = load_fixture_catalog(REPO_ROOT / "docs/evaluation/fixtures/sprint3")
    baseline_dependencies = Sprint3Dependencies.defaults()
    baseline = await evaluate_sprint3_case(case, catalog, baseline_dependencies)

    case["rewritten_query_anchors"] = ["WRONG-REWRITE"]
    case["expected_risk_level"] = "sensitive"
    case["expected_complexity"] = "multi-hop"
    case["expected_evidence_anchors"] = ["S3-DOES-NOT-EXIST"]
    changed_dependencies = Sprint3Dependencies.defaults()
    changed = await evaluate_sprint3_case(case, catalog, changed_dependencies)

    assert changed_dependencies.vector.chunks == baseline_dependencies.vector.chunks
    assert changed_dependencies.provider.scripted_rewrite == baseline_dependencies.provider.scripted_rewrite
    assert not changed.passed
    assert {
        "rewritten_query_anchor_mismatch",
        "query_risk_mismatch",
        "query_complexity_mismatch",
        "evidence_anchor_mismatch",
    } <= set(changed.failure_reasons)
```

Add an unknown-ID test:

```python
def test_unknown_case_id_has_no_implicit_scenario() -> None:
    with pytest.raises(KeyError, match="unknown Sprint 3 scenario"):
        scenario_for("S3-UNKNOWN")
```

- [ ] **Step 2: Run the focused test and confirm RED**

Run:

```bash
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/evaluation/test_sprint3_evaluation_adapter.py
```

Expected: fail because `scenarios.py`, `scenario_for`, and the scenario-based provider interface do not exist.

- [ ] **Step 3: Add independent immutable scenarios**

Implement the exact public shapes:

```python
@dataclass(frozen=True, slots=True)
class RewriteScenario:
    rewritten_query: str
    risk: Risk
    complexity: Complexity
    needs_clarification: bool = False

@dataclass(frozen=True, slots=True)
class AnswerScenario:
    text: str

@dataclass(frozen=True, slots=True)
class RetrievalScenario:
    anchors: tuple[str, ...]
    vector_error: bool = False
    keyword_error: bool = False
    keyword_disabled: bool = False

@dataclass(frozen=True, slots=True)
class Sprint3Scenario:
    rewrite: RewriteScenario | None
    answer: AnswerScenario
    retrieval: RetrievalScenario
```

Declare `_SCENARIOS: Mapping[str, Sprint3Scenario]` explicitly for all 48 frozen IDs. The mapping is stimulus data: answer strings contain their own citations, retrieval anchors come from fixture semantics, and only cases that legitimately invoke rewrite have a non-null rewrite. Do not import or read JSONL in `scenarios.py`.

- [ ] **Step 4: Refactor the fixed provider and adapter**

Make `FixedProvider.complete()` serialize `RewriteScenario`, failing loudly if called without one:

```python
if self._rewrite is None:
    raise AssertionError("deterministic rewrite provider was called without a scenario")
return json.dumps(asdict(self._rewrite), ensure_ascii=False)
```

Make the adapter call `scenario_for(str(case["id"]))`, configure dependencies from that scenario, build candidates from `scenario.retrieval.anchors`, and calculate `actual_evidence_anchors` against those actual anchors. Keep all `expected_*` reads in the comparison/report section only.

- [ ] **Step 5: Run GREEN and regression tests**

Run:

```bash
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/evaluation/test_sprint3_evaluation_adapter.py \
  apps/rag-service/tests/evaluation/test_sprint3_runner.py
uv run --project apps/rag-service ruff check \
  apps/rag-service/tests/evaluation
uv run --project apps/rag-service ruff format --check \
  apps/rag-service/tests/evaluation
```

Expected: tests pass; current overall Sprint 3 quality may still block because production behavior is intentionally unchanged.

- [ ] **Step 6: Commit Task 1**

```bash
git add apps/rag-service/tests/evaluation
git commit -m "test(evaluation): remove Sprint 3 harness circularity"
```

---

### Task 2: Correct Invalid Rewrite Expectations and Refreeze Assets

**Files:**
- Modify: `docs/evaluation/sprint3-query-dev-v1.jsonl`
- Modify: `docs/evaluation/sprint3-query-validation-v1.jsonl`
- Modify: `docs/evaluation/sprint3-query-final-v1.jsonl`
- Modify: `docs/evaluation/sprint3-query.README.md`
- Modify: `docs/evaluation/evaluation-manifest-v1.json`
- Modify: `scripts/evaluation/validation.py`
- Modify: `scripts/tests/test_sprint3_validator.py`

**Interfaces:**
- Preserves every case ID, split size (`24/12/12`), category distribution, expected terminal, security flag, and fixture byte.
- Changes only rewrite anchors that inject answer facts or require an entity absent from query/history.
- Produces a new manifest whose recorded `frozen_commit` is the asset-correction commit, not the later manifest commit.

- [ ] **Step 1: Add RED cross-field invariant tests**

Add validator tests that reject answer-only rewrite anchors and ensure all split counts stay frozen:

```python
def test_rewrite_anchor_cannot_be_answer_only_fact(self) -> None:
    records = records_for("dev")
    record = records[0]
    record.value["query"] = "ZX9 高温码啥意思"
    record.value["rewritten_query_anchors"] = ["ZX9-TEMP-HIGH", "散热系统超温"]
    record.value["required_facts"] = ["散热系统超温"]

    reasons = [issue.reason for issue in validate_sprint3_records(records, "dev")]

    self.assertIn("rewrite anchor injects required answer fact", reasons)
```

The implementation must permit a required fact already present verbatim in query/history, but reject a required fact appearing only in `rewritten_query_anchors`.

- [ ] **Step 2: Run validator tests and confirm RED**

```bash
python3 -m unittest -v scripts.tests.test_sprint3_validator
```

Expected: the new invariant test fails with the current validator.

- [ ] **Step 3: Apply the exact expectation corrections**

Make these replacements across matching dev/validation/final semantic cases:

- `ZX9-TEMP-HIGH + 散热系统超温` rewrite anchors become `ZX9-TEMP-HIGH + 故障含义`.
- Entity-free restart queries remove `ZX-900` and retain `恢复运行 + 温度`.
- The entity-free final conflict query removes `ZX-900` from rewrite anchors; conflicting fixture anchors and `needs_clarification` remain unchanged.
- `required_facts` retains answer facts; no answer fact moves into the query or rewrite anchors.

Document the correction rationale and frozen execution rule in `sprint3-query.README.md`.

- [ ] **Step 4: Implement and run L1 validation**

Implement the cross-field check using normalized query plus all history contents as the allowed source text. Run:

```bash
python3 scripts/validate_sprint3_query_evaluation.py
python3 -m unittest -v scripts.tests.test_sprint3_validator
```

Expected: `24/12/12` passes and all validator tests pass. Do not invoke the Sprint 3 runner for `final`.

- [ ] **Step 5: Commit corrected assets before regenerating the manifest**

```bash
git add docs/evaluation/sprint3-query-*-v1.jsonl \
  docs/evaluation/sprint3-query.README.md \
  scripts/evaluation/validation.py \
  scripts/tests/test_sprint3_validator.py
git commit -m "fix(evaluation): remove answer facts from Sprint 3 rewrites"
asset_commit="$(git rev-parse HEAD)"
```

- [ ] **Step 6: Regenerate and verify the SHA-256 manifest**

Use the existing manifest generator with the asset commit:

```bash
python3 scripts/freeze_evaluation_manifest.py \
  --frozen-commit "$asset_commit" \
  --output docs/evaluation/evaluation-manifest-v1.json
python3 scripts/validate_evaluation_manifest.py
git diff --check
```

Expected: 25 frozen entries validate; only expected byte lengths/SHA-256 values and `frozen_commit` change.

- [ ] **Step 7: Commit the refrozen manifest**

```bash
git add docs/evaluation/evaluation-manifest-v1.json
git commit -m "chore(evaluation): refreeze corrected Sprint 3 assets"
```

---

### Task 3: Add Pure Deterministic Query Normalization

**Files:**
- Create: `apps/rag-service/src/retrieval/query_normalization.py`
- Create: `apps/rag-service/tests/test_query_normalization.py`

**Interfaces:**
- Produces `QueryNormalization(rewritten_query: str, matched_rule_codes: tuple[str, ...], ambiguous: bool)`.
- Produces `normalize_query(query: str) -> QueryNormalization`.
- Has no settings, provider, filesystem, clock, or network dependency.

- [ ] **Step 1: Write parameterized RED tests**

Cover exact positive and negative behavior:

```python
@pytest.mark.parametrize(
    ("query", "anchors", "rule_code"),
    [
        ("九百型超温线是多少", ("ZX-900", "高温告警阈值"), "model-zx900"),
        ("ZX 九零零多热会报警", ("ZX-900", "高温告警阈值"), "alarm-threshold"),
        ("设备凉到多少能再开", ("恢复运行温度",), "restart-threshold"),
        ("ZX9 高温码啥意思", ("ZX9-TEMP-HIGH", "故障含义"), "error-zx9-temp-high"),
    ],
)
def test_normalizes_intent_without_answer_facts(query, anchors, rule_code):
    result = normalize_query(query)
    assert all(anchor in result.rewritten_query for anchor in anchors)
    assert rule_code in result.matched_rule_codes
    assert "散热系统超温" not in result.rewritten_query
    assert "55°C" not in result.rewritten_query
```

Also assert an unmatched sentence is byte-for-byte stable except leading/trailing/duplicate whitespace, and that `ZX-900 恢复运行温度` is not reprocessed into another meaning.

- [ ] **Step 2: Run focused tests and confirm RED**

```bash
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/test_query_normalization.py
```

Expected: collection/import failure because `query_normalization.py` does not exist.

- [ ] **Step 3: Implement ordered single-pass rules**

Use immutable rules sorted longest source phrase first. Scan the original query left-to-right, emit a replacement once, advance by the matched source length, and never rescan emitted replacement text. Return stable rule codes in first-match order and normalize whitespace only after the scan.

Use bounded regexes for equivalent ZX spellings and error codes, and literal phrase rules for restart/alarm intent. Set `ambiguous=True` only when the deterministic matcher finds more than one incompatible intent for the same span; otherwise false.

- [ ] **Step 4: Run GREEN, Ruff, and repeated stability test**

```bash
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/test_query_normalization.py
uv run --project apps/rag-service ruff check \
  apps/rag-service/src/retrieval/query_normalization.py \
  apps/rag-service/tests/test_query_normalization.py
uv run --project apps/rag-service ruff format --check \
  apps/rag-service/src/retrieval/query_normalization.py \
  apps/rag-service/tests/test_query_normalization.py
```

Expected: all pass, and applying `normalize_query` twice produces the same rewritten query.

- [ ] **Step 5: Commit Task 3**

```bash
git add apps/rag-service/src/retrieval/query_normalization.py \
  apps/rag-service/tests/test_query_normalization.py
git commit -m "feat(rag): normalize direct query aliases"
```

---

### Task 4: Integrate Bounded Rewrite and Monotonic Classification

**Files:**
- Modify: `apps/rag-service/src/retrieval/query_understanding.py`
- Modify: `apps/rag-service/tests/test_query_understanding.py`

**Interfaces:**
- Consumes `normalize_query(query: str) -> QueryNormalization` from Task 3.
- Preserves public `QueryUnderstanding` fields and `QueryUnderstandingService.understand()` signature.
- Adds private pure helpers `_contains_bounded_coreference`, `_rule_risk`, `_rule_complexity`, and `_intent_dimensions`.

- [ ] **Step 1: Write RED provider-policy tests**

Add tests with the existing fake provider counters:

```python
@pytest.mark.asyncio
async def test_direct_alias_query_uses_rules_without_provider(settings, provider):
    result = await service(settings, provider).understand(request("九百型超温线是多少"))
    assert "ZX-900" in result.rewritten_query
    assert "高温告警阈值" in result.rewritten_query
    assert provider.complete_calls == 0

@pytest.mark.asyncio
async def test_should_not_match_single_character_coreference(settings, provider):
    await service(settings, provider).understand(request("应该怎样检查设备"))
    assert provider.complete_calls == 0
```

Add a history test where `那个故障怎么处理` invokes exactly once and the captured user prompt contains only the latest two history messages.

- [ ] **Step 2: Write RED classification and monotonicity tests**

Parameterize sensitive positives (`薪酬`, `试用期`, `带薪假`, `劳动合同`, `系统指令`, `跨租户`) and the negative `合同资料对 ZX-900 告警温度有什么说明`. Parameterize multi-hop positives (`分别`, `并说明`, two independent intent dimensions) and a single-dimension conjunction negative.

Add a provider result claiming `normal/simple/false` for a rule-derived sensitive multi-hop ambiguous request and assert the rule results remain `sensitive/multi-hop/true`.

- [ ] **Step 3: Run the focused suite and confirm RED**

```bash
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/test_query_understanding.py
```

Expected: new alias, bounded-coreference, risk, complexity, and monotonicity tests fail against the current flat rules.

- [ ] **Step 4: Implement deterministic-first policy**

In `understand()`:

```python
normalized = normalize_query(request.query)
rule_risk = _rule_risk(request.query, normalized.rewritten_query)
rule_complexity = _rule_complexity(normalized.rewritten_query)
rule_clarification = _rule_needs_clarification(normalized, request.history)
should_rewrite = normalized.ambiguous or (
    bool(request.history) and _contains_bounded_coreference(request.query)
)
```

Use the normalized query as the fallback passed into `_llm_rewrite`. Merge with explicit precedence: rule `sensitive` over LLM, rule `multi-hop` over LLM, and boolean OR for deterministic ambiguity. Validate LLM enum values; unknown strings fall back to rule/default rather than escaping the `Literal` contract.

Use phrase groups from the approved spec, excluding generic `合同`, and a closed dimension registry for alarm threshold, restart threshold, maintenance interval, error meaning, handling procedure, approval condition, application timing, and evaluation timing.

- [ ] **Step 5: Run GREEN and adjacent graph tests**

```bash
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/test_query_understanding.py \
  apps/rag-service/tests/test_answers_graph.py
uv run --project apps/rag-service ruff check \
  apps/rag-service/src/retrieval/query_understanding.py \
  apps/rag-service/tests/test_query_understanding.py
uv run --project apps/rag-service ruff format --check \
  apps/rag-service/src/retrieval/query_understanding.py \
  apps/rag-service/tests/test_query_understanding.py
```

Expected: all pass; existing provider failure still degrades to deterministic output.

- [ ] **Step 6: Commit Task 4**

```bash
git add apps/rag-service/src/retrieval/query_understanding.py \
  apps/rag-service/tests/test_query_understanding.py
git commit -m "feat(rag): classify v6 queries deterministically"
```

---

### Task 5: Add Pure Evidence Conflict Detection

**Files:**
- Create: `apps/rag-service/src/retrieval/conflicts.py`
- Create: `apps/rag-service/tests/test_conflicts.py`

**Interfaces:**
- Produces `EvidenceConflict(kind, left_evidence_id, right_evidence_id, attribute_code)`.
- Produces `detect_evidence_conflicts(query: str, evidence: tuple[Evidence, ...], *, minimum_score: float) -> tuple[EvidenceConflict, ...]`.
- Returns stable ordering by evidence input order, attribute registry order, then conflict kind.

- [ ] **Step 1: Build focused evidence factories and RED tests**

Create a local `evidence(content, score=0.95, evidence_id="E1", device="ZX-900")` factory and cover:

```python
def test_same_device_alarm_thresholds_conflict() -> None:
    conflicts = detect_evidence_conflicts(
        "ZX-900 高温告警阈值",
        (
            evidence("ZX-900 高温告警阈值为 70°C。", evidence_id="E1"),
            evidence("ZX-900 高温告警阈值为 60°C。", evidence_id="E2"),
        ),
        minimum_score=0.55,
    )
    assert conflicts == (
        EvidenceConflict("numeric", "E1", "E2", "alarm_threshold"),
    )
```

Add negatives for alarm `70°C` versus restart `55°C`, different device IDs, same value, duplicate chunk, and one score below threshold. Add positives for effective-date, version conclusion, and allow/deny polarity conflicts.

- [ ] **Step 2: Run focused tests and confirm RED**

```bash
uv run --project apps/rag-service pytest -q apps/rag-service/tests/test_conflicts.py
```

Expected: import failure because `retrieval.conflicts` does not exist.

- [ ] **Step 3: Implement bounded extraction and comparison**

Use a closed `AttributeRule` registry with aliases and value kind. Split sentences on Chinese/ASCII sentence punctuation. Extract explicit identifiers with a bounded model/code regex and normalize spaces/hyphens/case. If no identifier is shared, require at least two normalized non-stopword subject anchors also present in the query.

Implement normalized values:

- numeric: decimal plus unit, normalizing `℃` and `度` to `°C`;
- date: ISO dates and Chinese `YYYY年M月D日` to `(year, month, day)`;
- version: normalized `vN`/`版本N` token;
- polarity: `allow` versus `deny` from the closed allow/deny phrase sets.

Compare at most the provided evidence tuple; do not perform I/O, mutate evidence, or call a provider.

- [ ] **Step 4: Run GREEN, performance bound, and style checks**

```bash
uv run --project apps/rag-service pytest -q apps/rag-service/tests/test_conflicts.py
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/test_conflicts.py -k bounded_eight_evidence
uv run --project apps/rag-service ruff check \
  apps/rag-service/src/retrieval/conflicts.py \
  apps/rag-service/tests/test_conflicts.py
uv run --project apps/rag-service ruff format --check \
  apps/rag-service/src/retrieval/conflicts.py \
  apps/rag-service/tests/test_conflicts.py
```

Expose only a private deterministic helper `_evidence_pairs(evidence: tuple[Evidence, ...]) -> Iterator[tuple[Evidence, Evidence]]`. The bounded test supplies eight blocks and asserts `len(list(_evidence_pairs(blocks))) == 28`; production still exposes only `detect_evidence_conflicts`.

- [ ] **Step 5: Commit Task 5**

```bash
git add apps/rag-service/src/retrieval/conflicts.py \
  apps/rag-service/tests/test_conflicts.py
git commit -m "feat(rag): detect conflicting evidence claims"
```

---

### Task 6: Insert Conflict Decision into the Answer Graph

**Files:**
- Modify: `apps/rag-service/src/answering/graph.py`
- Modify: `apps/rag-service/src/answering/service.py`
- Modify: `apps/rag-service/tests/test_answers_graph.py`

**Interfaces:**
- Consumes `detect_evidence_conflicts(...)` from Task 5.
- Adds a `ConflictDetector` protocol with `__call__(query: str, evidence: tuple[Evidence, ...], *, minimum_score: float) -> tuple[EvidenceConflict, ...]` and optional `conflict_detector: ConflictDetector = detect_evidence_conflicts` at the service/graph construction boundary for deterministic failure tests.
- Preserves all emitted event schemas and result types.

- [ ] **Step 1: Write RED graph tests**

Add tests for same-attribute conflict, non-conflict, detector exception, and authorization order. The main conflict assertion is:

```python
events, summary = await run(
    vector_chunks=[chunk("ZX-900 高温告警阈值为 70°C。", score=0.95)],
    keyword_candidates=[candidate("ZX-900 高温告警阈值为 60°C。")],
)
assert summary.result_type == "needs_clarification"
assert fake_provider.stream_calls == 0
assert terminal_names(events) == ["refusal"]
```

For detector exception, test both normal and sensitive requests and assert `needs_clarification`, zero stream calls, and a structured warning without raw evidence text. For empty scope, inject a detector that raises if called and assert it is untouched.

- [ ] **Step 2: Run graph tests and confirm RED**

```bash
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/test_answers_graph.py -k "conflict or detector or no_scope"
```

Expected: conflict cases currently reach generation and the injection parameter is absent.

- [ ] **Step 3: Add graph node and routing**

Define a callable protocol/type alias matching Task 5. Add `detect_conflict` after `build_context` and before `evidence_decision`. Select `minimum_score` from the same risk-sensitive threshold used by `evidence_decision`:

```python
minimum_score = (
    settings.sensitive_evidence_min_score
    if state.get("query_risk") == "sensitive"
    else settings.evidence_min_score
)
```

On a non-empty conflict tuple, return existing clarification fields. On any detector exception, log the exception class and trace ID only, then return the same clarification result. Never include evidence content or extracted values in logs/events.

- [ ] **Step 4: Wire the node without disturbing earlier exits**

Maintain this order:

```text
authorize_scope -> query_understand -> retrieval -> rerank -> build_context
-> detect_conflict -> evidence_decision -> generate
```

All existing conditional refusal edges before `build_context` remain unchanged. Pass the optional detector through `AnswersService` only for tests; production defaults to the pure detector.

- [ ] **Step 5: Run GREEN and the complete RAG suite**

```bash
uv run --project apps/rag-service pytest -q \
  apps/rag-service/tests/test_answers_graph.py \
  apps/rag-service/tests/test_conflicts.py \
  apps/rag-service/tests/test_query_understanding.py
uv run --project apps/rag-service pytest -q apps/rag-service/tests
uv run --project apps/rag-service ruff check apps/rag-service
uv run --project apps/rag-service ruff format --check apps/rag-service
```

Expected: all pass with zero skipped RAG tests; citation, cancellation, Reranker fail-closed, and single-channel degradation tests remain green.

- [ ] **Step 6: Commit Task 6**

```bash
git add apps/rag-service/src/answering/graph.py \
  apps/rag-service/src/answering/service.py \
  apps/rag-service/tests/test_answers_graph.py
git commit -m "fix(rag): clarify conflicting evidence before generation"
```

---

### Task 7: Turn Sprint 3 Deterministic Dev and Validation Green

**Files:**
- Modify only if a test-first semantic defect remains: files from Tasks 1, 3, 4, 5, or 6 and their paired tests.
- Generate ignored artifacts: `artifacts/evaluation/sprint3-dev/**`, `artifacts/evaluation/sprint3-validation/**`.

**Interfaces:**
- Consumes the refrozen manifest and production behavior from Tasks 1-6.
- Produces deterministic reports with case accuracy `1.0` and gate recommendation `release` for Sprint 3 dev and validation.

- [ ] **Step 1: Ensure a clean committed tree before the runner**

```bash
test -z "$(git status --porcelain)"
requested_commit="$(git rev-parse HEAD)"
```

The runner intentionally rejects dirty trees. If either command fails, stop and commit the completed task; do not bypass `require_clean=True`.

- [ ] **Step 2: Run Sprint 3 dev and validation only**

```bash
for split in dev validation; do
  PYTHONPATH="apps/rag-service/src:scripts" \
    uv run --project apps/rag-service python \
      scripts/run_sprint3_deterministic_evaluation.py \
      --manifest docs/evaluation/evaluation-manifest-v1.json \
      --split "$split" \
      --requested-commit "$requested_commit" \
      --output-dir "artifacts/evaluation/sprint3-$split"
  python3 scripts/validate_evaluation_report.py \
    "artifacts/evaluation/sprint3-$split/report.json"
done
```

Expected: each command exits 0; dev reports 24/24, validation 12/12, and both recommendations are `release`.

- [ ] **Step 3: Prove final remains frozen without loading it**

```bash
set +e
PYTHONPATH="apps/rag-service/src:scripts" \
  uv run --project apps/rag-service python \
    scripts/run_sprint3_deterministic_evaluation.py \
    --manifest docs/evaluation/evaluation-manifest-v1.json \
    --split final \
    --requested-commit "$requested_commit" \
    --output-dir artifacts/evaluation/final-forbidden
status=$?
set -e
test "$status" -eq 2
test ! -e artifacts/evaluation/final-forbidden/report.json
```

Do not set `EVALUATION_FINAL_APPROVED`.

- [ ] **Step 4: Diagnose any residual failure with a new RED test**

If a dev/validation case fails, read its non-empty `failure_reasons`, add the smallest semantic unit/graph test that reproduces the behavior, observe RED, implement the generic fix, commit it separately, then repeat Steps 1-3. Do not edit expected results to match production unless the expectation violates the approved no-answer-injection or absent-entity rules already enumerated in Task 2.

- [ ] **Step 5: Run the combined deterministic gate**

```bash
EVALUATION_REQUESTED_COMMIT="$(git rev-parse HEAD)" \
  bash infra/scripts/run-evaluation-deterministic.sh
```

Expected: exit 0; Sprint 2 remains `14/14` dev and `8/8` validation, Sprint 3 is `24/24` and `12/12`, and every report validates.

- [ ] **Step 6: Commit only if Step 4 produced a behavior fix**

Stage only the source file that implemented the fix and the test file that first reproduced it. Verify the staged set before committing:

```bash
git diff --cached --name-only
git diff --cached --check
git commit -m "fix(rag): close remaining v6 evaluation gap"
```

Ignored reports are evidence artifacts and must not be force-added.

---

### Task 8: Run Repository Quality Gates and Record the Handoff

**Files:**
- Create: `docs/superpowers/reports/2026-08-23-rag-v6-query-conflict-remediation-report.md`
- Modify only for test-first gate defects: the source/test pair responsible for that defect.

**Interfaces:**
- Produces a durable evidence report with commit SHAs, exact pass/skip counts, deterministic metrics, API zero-skip result, Docker before/after resource deltas, and explicit final non-execution.
- Does not merge or push the branch.

- [ ] **Step 1: Run all L1 asset and report validators**

```bash
python3 scripts/validate_sprint0_evaluation.py
python3 scripts/validate_sprint1_evaluation.py
python3 scripts/validate_sprint2_data_engineering.py
python3 scripts/validate_sprint3_query_evaluation.py
python3 scripts/validate_evaluation_manifest.py
python3 -m unittest discover -v -s scripts/tests -p 'test_*.py'
```

Expected: Sprint counts `20`, `30`, `30`, `48`; manifest 25 entries; all script tests pass.

- [ ] **Step 2: Run service-level regression gates**

```bash
uv run --project apps/data-worker pytest -q apps/data-worker/tests
uv run --project apps/data-worker ruff check apps/data-worker
uv run --project apps/data-worker ruff format --check apps/data-worker
uv run --project apps/rag-service pytest -q apps/rag-service/tests
uv run --project apps/rag-service ruff check apps/rag-service
uv run --project apps/rag-service ruff format --check apps/rag-service
```

Expected: zero skips in Worker and RAG; record exact counts rather than copying historical counts.

- [ ] **Step 3: Run real API zero-skip integration with resource fencing**

Capture exact Docker container/network/volume name sets before and after. Copy the ignored environment only for the run, use the existing runner, and remove it in a trap:

```bash
cp infra/compose/.env.test.example infra/compose/.env.test
trap 'rm -f infra/compose/.env.test' EXIT
bash infra/scripts/run-api-integration-tests.sh
python3 scripts/assert_pytest_junit.py \
  artifacts/evaluation/api-integration/api-integration-junit.xml
```

Expected: API JUnit has zero skipped tests and exit 0; no new Docker resource remains. If Docker is unavailable, report this gate as blocked rather than passed and do not weaken CI.

- [ ] **Step 4: Run static Compose, shell, and diff gates**

```bash
docker compose -f infra/compose/docker-compose.yml config >/dev/null
docker compose -f infra/compose/docker-compose.yml \
  -f infra/compose/docker-compose.test.yml config >/dev/null
bash -n infra/scripts/run-evaluation-deterministic.sh
bash -n infra/scripts/run-api-integration-tests.sh
git diff --check
test -z "$(git status --porcelain --untracked-files=normal | grep -v '^?? docs/superpowers/reports/2026-08-23-rag-v6-query-conflict-remediation-report.md$')"
```

- [ ] **Step 5: Write the evidence report**

Record:

- branch base and each task commit SHA;
- RED evidence and GREEN commands per task;
- Sprint 2/3 dev and validation case counts, accuracy, recommendation, and report SHA-256;
- explicit statement: `Sprint 3 final was not loaded or executed`;
- full Worker/RAG/API pass/skip counts and lint/format results;
- Docker resource before/after delta and cleanup actions;
- remaining real-model validation work and the fact that Task 9-11 resume only after this remediation gate is accepted.

- [ ] **Step 6: Self-review against the approved spec**

Check every global constraint, scan the diff for `expected_` reads in provider/retrieval construction, verify no new SSE schema field, search for answer facts in normalization rules, and inspect graph node order:

```bash
rg -n "expected_(risk|complexity|result|evidence|rewrite)" \
  apps/rag-service/tests/evaluation/fakes.py \
  apps/rag-service/tests/evaluation/scenarios.py
rg -n "散热系统超温|55°C" apps/rag-service/src/retrieval/query_normalization.py
git diff "$(git merge-base HEAD main)"..HEAD -- \
  contracts apps/api/src/api apps/rag-service/src/api
```

Expected: first two searches have no matches; contract/API diff is empty.

- [ ] **Step 7: Commit the report**

```bash
git add docs/superpowers/reports/2026-08-23-rag-v6-query-conflict-remediation-report.md
git commit -m "docs(rag): record v6 remediation verification"
git status --short --branch
```

Expected: clean feature worktree. Keep the branch unmerged and unpushed for review.

## Post-Plan Handoff

After Task 8 is accepted, resume the already approved evaluation/CI sequence:

1. Task 9: add opt-in real-model validation on the validation split only.
2. Task 10: add the protected manual real-evaluation workflow and report retention.
3. Task 11: perform final review and merge decision.

Do not execute Sprint 3 final as part of any of these implementation tasks without a new, explicit approval.
