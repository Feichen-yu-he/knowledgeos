from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.evaluation.jsonl import AssetValidationError, load_jsonl
from scripts.evaluation.validation import find_sensitive_issues, validate_fields


class JsonlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def write(self, content: str) -> Path:
        path = self.root / "cases.jsonl"
        path.write_text(content, encoding="utf-8")
        return path

    def test_load_jsonl_preserves_file_line_and_case_id(self) -> None:
        records = load_jsonl(self.write('{"id":"S2-D01","category":"parsing"}\n'))

        self.assertEqual(records[0].line_number, 1)
        self.assertEqual(records[0].case_id, "S2-D01")
        self.assertEqual(records[0].value["category"], "parsing")

    def test_blank_line_fails_with_actionable_location(self) -> None:
        path = self.write('{"id":"S2-D01"}\n\n')

        with self.assertRaisesRegex(AssetValidationError, r"cases\.jsonl:2.*blank line"):
            load_jsonl(path)

    def test_non_object_and_duplicate_id_fail(self) -> None:
        path = self.write('["not-an-object"]\n{"id":"A"}\n{"id":"A"}\n')

        with self.assertRaises(AssetValidationError) as raised:
            load_jsonl(path)

        rendered = str(raised.exception)
        self.assertIn("JSON value must be an object", rendered)
        self.assertIn("duplicate case id: A", rendered)

    def test_unknown_field_reports_file_line_and_case(self) -> None:
        record = load_jsonl(self.write('{"id":"S2-D01","extra":true}\n'))[0]

        issues = validate_fields(record, allowed={"id"}, required={"id"})

        self.assertIn("cases.jsonl:1 case=S2-D01 unknown field: extra", issues[0].render())

    def test_sensitive_uuid_and_secret_key_are_rejected(self) -> None:
        record = load_jsonl(
            self.write(
                '{"id":"S3-D01","notes":"tenant 123e4567-e89b-12d3-a456-426614174000",'
                '"api_key":"secret"}\n'
            )
        )[0]

        reasons = [issue.reason for issue in find_sensitive_issues(record)]

        self.assertTrue(any("UUID" in reason for reason in reasons))
        self.assertTrue(any("forbidden key" in reason for reason in reasons))


if __name__ == "__main__":
    unittest.main()
