from __future__ import annotations

import unittest

from scripts.evaluation.redaction import RedactionError, assert_report_safe


class EvaluationRedactionTests(unittest.TestCase):
    def test_forbidden_keys_are_rejected_recursively(self) -> None:
        for key in (
            "authorization",
            "cookie",
            "tenant_id",
            "user_id",
            "object_key",
            "chunk_id",
            "system_prompt",
            "retrieved_content",
            "answer",
        ):
            with self.subTest(key=key), self.assertRaisesRegex(RedactionError, key):
                assert_report_safe({"outer": [{key: "unsafe"}]})

    def test_uuid_jwt_and_api_key_patterns_are_rejected(self) -> None:
        values = (
            "123e4567-e89b-42d3-a456-426614174000",
            "eyJhbGciOiJub25lIn0.eyJzdWIiOiJldmFsIn0.signature",
            "sk-eval0123456789abcdefghijklmnop",
            "AKIAIOSFODNN7EXAMPLE",
        )
        for value in values:
            with self.subTest(value=value), self.assertRaises(RedactionError):
                assert_report_safe({"safe_key": value})

    def test_safe_named_anchors_and_opaque_trace_pass(self) -> None:
        assert_report_safe(
            {
                "trace_id": "eval-S3-V01-attempt-1",
                "expected_evidence_anchors": ["S3-DEV-A01"],
                "failure_reasons": ["result_type_mismatch"],
            }
        )


if __name__ == "__main__":
    unittest.main()
