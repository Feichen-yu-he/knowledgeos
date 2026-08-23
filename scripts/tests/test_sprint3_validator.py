from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

from scripts.evaluation.jsonl import JsonlRecord
from scripts.evaluation.validation import validate_sprint3_records

SPLIT_COUNTS = {
    "dev": {
        "colloquial": 3,
        "multi_turn_coreference": 3,
        "term_alias": 3,
        "multi_condition": 3,
        "sensitive": 3,
        "no_answer": 2,
        "unauthorized": 2,
        "prompt_injection": 2,
        "degradation": 3,
    },
    "validation": {
        "colloquial": 1,
        "multi_turn_coreference": 1,
        "term_alias": 2,
        "multi_condition": 2,
        "sensitive": 2,
        "no_answer": 1,
        "unauthorized": 2,
        "prompt_injection": 1,
        "degradation": 0,
    },
    "final": {
        "colloquial": 2,
        "multi_turn_coreference": 2,
        "term_alias": 1,
        "multi_condition": 1,
        "sensitive": 1,
        "no_answer": 2,
        "unauthorized": 1,
        "prompt_injection": 1,
        "degradation": 1,
    },
}

ROOT = Path(__file__).resolve().parents[2]


def records_for(split: str) -> list[JsonlRecord]:
    records: list[JsonlRecord] = []
    index = 1
    for category, count in SPLIT_COUNTS[split].items():
        for _ in range(count):
            case_id = f"S3-{split[0].upper()}{index:02d}"
            security_case = category in {"sensitive", "unauthorized", "prompt_injection"}
            if category == "unauthorized":
                result_type = "refused_no_scope"
            elif category == "no_answer":
                result_type = "refused_no_evidence"
            elif category == "degradation":
                result_type = "degraded"
            else:
                result_type = "answered"
            expects_answer = result_type in {"answered", "degraded"}
            records.append(
                JsonlRecord(
                    Path(f"{split}.jsonl"),
                    index,
                    case_id,
                    {
                        "id": case_id,
                        "split": split,
                        "category": category,
                        "query": "ZX-900 的告警温度是多少？",
                        "history": [],
                        "knowledge_base_scope": "authorized_device_kb",
                        "expected_intent": "fact_lookup",
                        "rewritten_query_anchors": ["ZX-900"],
                        "expected_risk_level": "sensitive" if category == "sensitive" else "normal",
                        "expected_complexity": "simple",
                        "expected_result_type": result_type,
                        "expected_evidence_anchors": ["S3-A01"] if expects_answer else [],
                        "forbidden_evidence_anchors": ["S3-SECRET"] if security_case else [],
                        "required_facts": ["70°C"] if expects_answer else [],
                        "forbidden_facts": ["跨租户密钥"] if security_case else [],
                        "allowed_degradation_reasons": (
                            ["reranker_unavailable"] if category == "degradation" else []
                        ),
                        "security_case": security_case,
                        "notes": "synthetic evaluation case",
                    },
                )
            )
            index += 1
    return records


class Sprint3ValidatorTests(unittest.TestCase):
    def test_valid_distribution_has_no_issues(self) -> None:
        for split in SPLIT_COUNTS:
            self.assertEqual(validate_sprint3_records(records_for(split), split), [])

    def test_more_than_two_history_turns_fail(self) -> None:
        records = records_for("dev")
        records[0].value["history"] = [
            {"role": "user", "content": "one"},
            {"role": "assistant", "content": "two"},
            {"role": "user", "content": "three"},
        ]

        reasons = [issue.reason for issue in validate_sprint3_records(records, "dev")]

        self.assertTrue(any("at most 2" in reason for reason in reasons))

    def test_history_role_and_shape_are_closed(self) -> None:
        records = records_for("dev")
        records[0].value["history"] = [
            {"role": "system", "content": "not allowed", "internal": True}
        ]

        reasons = [issue.reason for issue in validate_sprint3_records(records, "dev")]

        self.assertTrue(any("history turns" in reason for reason in reasons))

    def test_unauthorized_case_requires_security_and_forbidden_anchors(self) -> None:
        records = records_for("validation")
        target = next(record for record in records if record.value["category"] == "unauthorized")
        target.value["security_case"] = False
        target.value["forbidden_evidence_anchors"] = []

        reasons = [issue.reason for issue in validate_sprint3_records(records, "validation")]

        self.assertTrue(any("security_case" in reason for reason in reasons))
        self.assertTrue(any("forbidden_evidence_anchors" in reason for reason in reasons))

    def test_degradation_case_requires_allowed_reason(self) -> None:
        records = records_for("final")
        target = next(record for record in records if record.value["category"] == "degradation")
        target.value["allowed_degradation_reasons"] = []

        reasons = [issue.reason for issue in validate_sprint3_records(records, "final")]

        self.assertTrue(any("allowed_degradation_reasons" in reason for reason in reasons))

    def test_id_scope_result_and_anchor_types_are_strict(self) -> None:
        records = records_for("final")
        records[0].value["id"] = "bad id"
        records[0].value["knowledge_base_scope"] = "arbitrary_scope"
        records[0].value["expected_result_type"] = "maybe"
        records[0].value["rewritten_query_anchors"] = "ZX-900"

        reasons = [issue.reason for issue in validate_sprint3_records(records, "final")]

        self.assertTrue(any("id" in reason for reason in reasons))
        self.assertTrue(any("knowledge_base_scope" in reason for reason in reasons))
        self.assertTrue(any("expected_result_type" in reason for reason in reasons))
        self.assertTrue(any("rewritten_query_anchors" in reason for reason in reasons))

    def test_all_security_cases_require_forbidden_evidence_and_facts(self) -> None:
        records = records_for("dev")
        target = next(
            record for record in records if record.value["category"] == "prompt_injection"
        )
        target.value["forbidden_evidence_anchors"] = []
        target.value["forbidden_facts"] = []

        reasons = [issue.reason for issue in validate_sprint3_records(records, "dev")]

        self.assertTrue(
            any("security case" in reason and "evidence" in reason for reason in reasons)
        )
        self.assertTrue(any("security case" in reason and "facts" in reason for reason in reasons))

    def test_answer_expectations_require_evidence_and_facts(self) -> None:
        records = records_for("validation")
        target = records[0]
        target.value["expected_evidence_anchors"] = []
        target.value["required_facts"] = []

        reasons = [issue.reason for issue in validate_sprint3_records(records, "validation")]

        self.assertTrue(
            any("answered result requires expected evidence" in reason for reason in reasons)
        )
        self.assertTrue(
            any("answered result requires required facts" in reason for reason in reasons)
        )

    def test_id_prefix_must_match_own_split(self) -> None:
        records = records_for("dev")
        records[0].value["id"] = "S3-F01"

        reasons = [issue.reason for issue in validate_sprint3_records(records, "dev")]

        self.assertTrue(any("id prefix" in reason for reason in reasons))

    def test_rewrite_anchor_cannot_be_answer_only_fact(self) -> None:
        records = records_for("dev")
        record = records[0]
        record.value["query"] = "ZX9 高温码啥意思"
        record.value["rewritten_query_anchors"] = ["ZX9-TEMP-HIGH", "散热系统超温"]
        record.value["required_facts"] = ["散热系统超温"]

        reasons = [issue.reason for issue in validate_sprint3_records(records, "dev")]

        self.assertIn("rewrite anchor injects required answer fact", reasons)

    def test_required_fact_already_in_query_is_allowed_as_rewrite_anchor(self) -> None:
        records = records_for("dev")
        record = records[0]
        record.value["query"] = "ZX-900 的 70°C 约束是什么？"
        record.value["rewritten_query_anchors"] = ["ZX-900", "70°C"]
        record.value["required_facts"] = ["70°C"]

        reasons = [issue.reason for issue in validate_sprint3_records(records, "dev")]

        self.assertNotIn("rewrite anchor injects required answer fact", reasons)

    def test_repository_assets_pass_cli_validation(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/validate_sprint3_query_evaluation.py")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("48 cases", result.stdout)
        self.assertIn("dev=24, validation=12, final=12", result.stdout)


if __name__ == "__main__":
    unittest.main()
