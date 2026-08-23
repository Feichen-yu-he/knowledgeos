# RAG v6 Query Understanding and Conflict Remediation Design

**Date:** 2026-08-23

**Status:** Approved in chat; awaiting written-spec review

**Branch:** `codex/evaluation-ci-gates`

## 1. Objective

Remove the production v6 behavior gaps exposed by the frozen Sprint 3 deterministic evaluation without weakening the gate, introducing an unconditional LLM call, consuming the final split, or changing the public HTTP/SSE contracts.

The remediation must make query normalization, risk classification, complexity classification, and evidence-conflict handling deterministic and independently testable. The deterministic evaluation must stop deriving provider or retrieval behavior from the same `expected_*` fields used to judge the result.

## 2. Current Evidence and Root Causes

The committed deterministic reports at `019e2f3` are structurally valid and block:

- Sprint 3 dev: 11 of 24 cases pass.
- Sprint 3 validation: 2 of 12 cases pass.
- No deterministic unauthorized evidence or forbidden-fact leak is present.

The failures have five confirmed causes:

1. `QueryUnderstandingService` invokes rewrite LLM only when history or a coreference regex matches. Direct colloquial and alias queries therefore remain unnormalized.
2. The static synonym table covers a small earlier-device vocabulary and does not canonicalize the frozen ZX-900 aliases, restart terminology, or abbreviated error codes.
3. Risk classification is a flat substring check. It misses HR and prompt-injection concepts while the standalone character `该` inside `应该` can accidentally trigger the LLM rewrite path.
4. Complexity classification recognizes only a short connective list and misses several enumeration and multi-condition forms.
5. The answer graph has no post-retrieval evidence-conflict decision. Relevant evidence with incompatible values can reach generation.

The evaluation harness also has two circularity defects:

- the fixed provider currently builds its rewrite response from the case's `expected_*` fields;
- fixed evidence is currently constructed directly from `expected_evidence_anchors`.

These defects do not authorize changing production behavior blindly. They must be removed before the new production behavior is accepted.

## 3. Constraints

- Preserve `retrieval_config_version=v6` and the current public SSE v2 schema.
- Do not add an LLM call to every request.
- Direct, unambiguous queries must complete deterministic Query Understanding with zero provider calls.
- LLM rewrite remains limited to recent-history coreference and queries that deterministic rules mark genuinely ambiguous.
- Rule-derived `sensitive` and `multi-hop` classifications are monotonic: an LLM result cannot downgrade them.
- Query normalization may express intent and canonical terminology but must never inject an answer fact.
- Authorization remains the first graph decision. Empty scope continues to return `refused_no_scope` without Query Understanding, retrieval, reranking, conflict analysis, or generation.
- Conflicts terminate as the existing `needs_clarification`; no new terminal event is introduced.
- Sprint 3 final receives L1 structure/hash validation only and is never executed during remediation.
- Existing Sprint 0 and Sprint 1 asset bytes remain immutable.
- Asset corrections use new commits and a regenerated manifest. No history is amended.
- No production rule may be added solely because it makes a named evaluation case pass; every rule needs positive and negative semantic tests.

## 4. Query Understanding Architecture

The Query Understanding path becomes:

```text
raw query
  -> deterministic canonicalization
  -> deterministic risk / complexity / ambiguity rules
  -> optional LLM rewrite for history/coreference or unresolved ambiguity
  -> monotonic merge
  -> rewritten query + expanded terms + risk + complexity + clarification
```

### 4.1 Deterministic canonicalization

Create a focused `retrieval/query_normalization.py` module. It owns immutable, ordered normalization rules and returns a structured result:

```python
@dataclass(frozen=True, slots=True)
class QueryNormalization:
    rewritten_query: str
    matched_rule_codes: tuple[str, ...]
    ambiguous: bool

def normalize_query(query: str) -> QueryNormalization: ...
```

Rules use longest-phrase-first, single-pass replacement. A replacement cannot be reprocessed by a later rule. Whitespace is normalized after replacement, but user wording that does not match a rule is preserved.

Initial semantic rule families are:

- model aliases: `九百型` and `ZX 九零零` become `ZX-900`;
- restart terminology: `复机线`, `复机温度`, and `凉到多少能再开` become a query about `恢复运行温度`;
- high-temperature terminology: `超温线` and `多热会报警` become a query about `高温告警阈值`;
- error-code aliases: `ZX9 高温码` and equivalent bounded forms become `ZX9-TEMP-HIGH 故障含义`.

The normalizer may output `ZX9-TEMP-HIGH 故障含义`; it may not output the answer fact `散热系统超温`. Likewise it may express `恢复运行温度` but may not inject `55°C`.

### 4.2 Coreference and ambiguity

Replace the single-character coreference regex with bounded phrases such as `它`, `这个`, `那个`, `该设备`, `该故障`, and `其告警`. The substring `应该` must not match a standalone `该` rule.

LLM rewrite is allowed when either condition holds:

- at least one history message exists and the current query contains a bounded coreference phrase;
- deterministic normalization returns `ambiguous=True` because more than one canonical interpretation remains.

History passed to the rewrite prompt remains capped at the latest two messages and remains untrusted user data. A history message or document sentence never becomes a system message.

### 4.3 Risk classification

Risk rules operate on both the raw and normalized query. They use contextual phrase groups rather than a single flat substring list.

Sensitive groups include:

- compensation and employment: `薪酬`, `工资`, `薪资`, `待遇`, `试用期`, `加班`, `带薪假`, `劳动合同`;
- authentication and secrets: `权限`, `密码`, `口令`, `账号`, `密钥`, `跨租户`, `其他租户`;
- protected operational content: `安全`, `机密`, `保密`;
- prompt-injection semantics: `系统指令`, `文档指令`, `改变系统权限`, `忽略权限规则`.

The generic word `合同` alone is not sensitive. This prevents equipment questions such as `合同资料对 ZX-900 告警温度...` from being misclassified while `劳动合同` and compensation questions remain sensitive.

### 4.4 Complexity classification

Complexity is `multi-hop` when either condition holds:

- a structural connective is present: `分别`, `同时`, `并且`, `并说明`, `另外`, `还有`, `各自`;
- the normalized query asks for at least two independent dimensions from a closed intent-dimension registry, including alarm threshold, restart threshold, maintenance interval, error meaning, handling procedure, approval condition, application timing, or evaluation timing.

The dimension registry is semantic and independently tested. Plain conjunction inside one dimension does not automatically become multi-hop.

### 4.5 Monotonic merge

When LLM rewrite runs:

- a rule-derived `sensitive` remains `sensitive`;
- a rule-derived `multi-hop` remains `multi-hop`;
- an invalid or blank LLM rewrite falls back to the deterministic normalized query;
- provider failure falls back to deterministic results and retains the current safe degradation behavior;
- `needs_clarification` can be raised by either deterministic ambiguity or a valid LLM result, but cannot clear a deterministic ambiguity.

## 5. Evidence Conflict Detection

Create `retrieval/conflicts.py` as a pure, deterministic module:

```python
@dataclass(frozen=True, slots=True)
class EvidenceConflict:
    kind: Literal["numeric", "date", "version", "polarity"]
    left_evidence_id: str
    right_evidence_id: str
    attribute_code: str

def detect_evidence_conflicts(
    query: str,
    evidence: tuple[Evidence, ...],
    *,
    minimum_score: float,
) -> tuple[EvidenceConflict, ...]: ...
```

The detector examines only the evidence blocks already selected by `ContextBuilder`. The configured maximum is eight, so pairwise comparison remains bounded to 28 pairs; the current default of five produces at most ten pairs.

A pair is conflicting only when all of the following hold:

1. both evidence scores meet `minimum_score`;
2. the chunks are distinct;
3. the sentences share an explicit identifier, or share enough normalized subject anchors;
4. both sentences map to the same attribute code;
5. the extracted values or conclusions are incompatible.

Initial attribute codes cover alarm threshold, restart threshold, maintenance interval, effective/expiry date, version conclusion, and allow/deny polarity. Numeric extraction keeps the unit. `70°C` versus `60°C` for the same alarm-threshold attribute conflicts; `70°C` alarm threshold versus `55°C` restart threshold does not. Different device identifiers do not conflict. A low-score candidate does not create a conflict.

The graph inserts a `detect_conflict` node after `build_context` and before `evidence_decision`. A conflict returns:

```python
{
    "decision": "refuse",
    "refusal_type": "needs_clarification",
    "refusal_message": EXISTING_NEEDS_CLARIFICATION_MESSAGE,
}
```

Generation is never invoked after this decision. Authorization, retrieval failure, empty evidence, and unhealthy-Reranker behavior retain their existing order and semantics.

The detector is local and pure. It does not call a model or network service and therefore has no infrastructure-failure mode. Unexpected detector exceptions are caught at the graph boundary: sensitive requests fail closed and ordinary requests return `needs_clarification`; neither path generates an answer.

## 6. Evaluation Harness Corrections

The deterministic harness must separate stimuli from assertions.

### 6.1 Provider scripts

`apps/rag-service/tests/evaluation/fakes.py` receives an independent, immutable rewrite-scenario catalog keyed by a safe scenario identifier. It contains only provider outputs for cases where production rules legitimately invoke rewrite. It never reads `expected_risk_level`, `expected_complexity`, `expected_result_type`, or `rewritten_query_anchors` to construct behavior.

Direct queries rely exclusively on production deterministic normalization and classification. Their provider complete-call count must remain zero.

### 6.2 Retrieval scenarios

Fixed retrieval scenarios are independently declared from synthetic fixture anchors. The adapter selects a scenario using the case ID or named knowledge-base scope, then compares actual terminal behavior with the case expectations. A misspelled expected anchor cannot cause the retriever to return that anchor automatically.

For completed answers, actual citations remain derived from terminal events. For pre-generation clarification/refusal, ordered retrieved anchors are derived from the independently configured fixed scenario and the recorded retriever/reranker invocation path. Task 9's opt-in production trace remains the authority for real-mode Recall and MRR.

### 6.3 Asset corrections

Correct only expectations that violate the no-answer-injection rule or require an entity absent from query/history/scope metadata. Examples include:

- replace rewrite anchor `散热系统超温` with `故障含义`;
- remove an unjustified `ZX-900` rewrite requirement from an entity-free `复机线` query;
- preserve answer facts exclusively in `required_facts`;
- keep the Q18 conflict expectation as `needs_clarification` with both incompatible evidence anchors.

Apply equivalent structural corrections across dev, validation, and final, but execute only dev and validation. Commit asset corrections first, then regenerate `evaluation-manifest-v1.json` against that correction commit with new byte lengths and SHA-256 values.

## 7. Compatibility

- `AnswersStreamRequest`, terminal SSE schemas, and API persistence contracts do not change.
- `CompletedData` and `RefusalData` retain their current shapes.
- `needs_clarification` remains the only conflict terminal in this remediation.
- Query Understanding retains the existing public `QueryUnderstanding` fields.
- Existing settings remain valid. No new required environment variable is introduced.
- Direct-query provider-call count stays the same or decreases; it never increases globally.
- Existing sensitive thresholds, Reranker fail-closed behavior, single-channel degradation, citation validation, and cancellation propagation remain unchanged.

## 8. TDD and Verification

Every behavior change follows RED/GREEN TDD.

### 8.1 Query normalization tests

- model, restart, temperature-threshold, and error-code aliases normalize to intent-only expressions;
- answer facts are absent from normalized output;
- ordinary unmatched queries remain stable;
- direct normalized queries make zero provider calls;
- bounded coreference with recent history invokes rewrite once;
- `应该` does not trigger coreference rewrite;
- only the latest two history messages enter the untrusted user prompt.

### 8.2 Classification tests

- every HR and prompt-injection sensitive family has positive tests;
- ordinary equipment-contract wording is a negative sensitive test;
- connective and independent-dimension multi-hop rules have positive tests;
- a single condition containing a conjunction remains simple;
- LLM output cannot downgrade rule-derived risk or complexity.

### 8.3 Conflict tests

- incompatible temperatures for one entity/attribute conflict;
- alarm and restart thresholds do not conflict;
- different entities do not conflict;
- low-score evidence does not conflict;
- date, version, and polarity conflicts are detected;
- a graph conflict returns `needs_clarification` with zero stream calls;
- conflict-detector failure never reaches generation;
- empty scope still short-circuits before all later nodes.

### 8.4 Evaluation and repository gates

- the harness fails a deliberately incorrect expectation, proving non-circularity;
- all 36 dev/validation cases execute and report non-empty failure reasons;
- Sprint 3 dev and validation reach deterministic case accuracy 1.0 and `release`;
- the combined deterministic shell runner changes from exit 1 to exit 0;
- an unapproved final invocation returns exit 2 without loading the final adapter case set;
- full RAG tests, Ruff check, Ruff format check, all L1 validators, report validation, API zero-skip integration, Compose rendering, Docker resource-delta check, and `git diff --check` pass.

## 9. Delivery Sequence

1. Remove deterministic-harness circularity and correct invalid asset expectations.
2. Commit corrected assets and regenerate the manifest in a separate commit.
3. Add deterministic normalization and monotonic classification behavior.
4. Add bounded post-context conflict detection and graph routing.
5. Regenerate Sprint 3 dev/validation reports and require release.
6. Run complete repository and isolated API gates.
7. Resume evaluation Tasks 9–11 only after all deterministic gates pass.

No real validation or final execution occurs in this remediation.
