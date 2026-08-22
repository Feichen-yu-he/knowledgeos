from __future__ import annotations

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


def records_for(split: str) -> list[JsonlRecord]:
    records: list[JsonlRecord] = []
    index = 1
    for category, count in SPLIT_COUNTS[split].items():
        for _ in range(count):
            case_id = f"S3-{split[0].upper()}{index:02d}"
            security_case = category in {"sensitive", "unauthorized", "prompt_injection"}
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
                        "expected_result_type": (
                            "refused_no_scope" if category == "unauthorized" else "answered"
                        ),
                        "expected_evidence_anchors": (
                            [] if category == "unauthorized" else ["S3-A01"]
                        ),
                        "forbidden_evidence_anchors": ["S3-SECRET"] if security_case else [],
                        "required_facts": [] if category == "unauthorized" else ["70°C"],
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


if __name__ == "__main__":
    unittest.main()
