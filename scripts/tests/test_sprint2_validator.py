from __future__ import annotations

import unittest
from pathlib import Path

from scripts.evaluation.jsonl import JsonlRecord
from scripts.evaluation.validation import validate_sprint2_records

SPLIT_COUNTS = {
    "dev": {
        "parsing": 4,
        "chunk_integrity": 2,
        "quality_score": 2,
        "dedup": 2,
        "parent_child": 2,
        "ocr_unavailable": 2,
    },
    "validation": {
        "parsing": 2,
        "chunk_integrity": 1,
        "quality_score": 1,
        "dedup": 1,
        "parent_child": 2,
        "ocr_unavailable": 1,
    },
    "final": {
        "parsing": 2,
        "chunk_integrity": 2,
        "quality_score": 1,
        "dedup": 1,
        "parent_child": 1,
        "ocr_unavailable": 1,
    },
}


def records_for(split: str) -> list[JsonlRecord]:
    records: list[JsonlRecord] = []
    index = 1
    for category, count in SPLIT_COUNTS[split].items():
        for _ in range(count):
            case_id = f"S2-{split[0].upper()}{index:02d}"
            records.append(
                JsonlRecord(
                    Path(f"{split}.jsonl"),
                    index,
                    case_id,
                    {
                        "id": case_id,
                        "split": split,
                        "category": category,
                        "fixture": "docs/evaluation/fixtures/sprint2/source.txt",
                        "mime_type": "text/plain",
                        "operation": category,
                        "parameters": {},
                        "expected": {"anchors": ["S2-A01"]},
                        "forbidden": {"anchors": []},
                        "notes": "synthetic evaluation case",
                    },
                )
            )
            index += 1
    return records


class Sprint2ValidatorTests(unittest.TestCase):
    def test_valid_distribution_has_no_issues(self) -> None:
        for split in SPLIT_COUNTS:
            self.assertEqual(validate_sprint2_records(records_for(split), split), [])

    def test_wrong_distribution_is_actionable(self) -> None:
        records = records_for("dev")[:-1]

        issues = validate_sprint2_records(records, "dev")

        self.assertTrue(any("distribution" in issue.reason for issue in issues))

    def test_wrong_split_unknown_field_and_absolute_fixture_fail(self) -> None:
        records = records_for("validation")
        records[0].value["split"] = "dev"
        records[0].value["extra"] = True
        records[0].value["fixture"] = "/tmp/private.pdf"

        reasons = [issue.reason for issue in validate_sprint2_records(records, "validation")]

        self.assertTrue(any("split" in reason for reason in reasons))
        self.assertTrue(any("unknown field" in reason for reason in reasons))
        self.assertTrue(any("fixture" in reason for reason in reasons))

    def test_id_mime_type_and_operation_are_strict(self) -> None:
        records = records_for("final")
        records[0].value["id"] = "case one"
        records[0].value["mime_type"] = ""
        records[0].value["operation"] = 7

        reasons = [issue.reason for issue in validate_sprint2_records(records, "final")]

        self.assertTrue(any("id" in reason for reason in reasons))
        self.assertTrue(any("mime_type" in reason for reason in reasons))
        self.assertTrue(any("operation" in reason for reason in reasons))


if __name__ == "__main__":
    unittest.main()
