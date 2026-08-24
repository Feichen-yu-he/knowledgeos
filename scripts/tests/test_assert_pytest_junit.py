from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.assert_pytest_junit import JunitFormatError, inspect_junit, main


class JunitAssertionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "junit.xml"

    def write(self, value: str) -> None:
        self.path.write_text(value, encoding="utf-8")

    def test_single_suite_and_nested_leaf_suites_are_aggregated(self) -> None:
        self.write('<testsuite tests="3" failures="0" errors="0" skipped="0"/>')
        self.assertEqual(inspect_junit(self.path).tests, 3)
        self.write(
            '<testsuites><testsuite name="a" tests="2" failures="0" errors="0" '
            'skipped="0"/><testsuite name="b" tests="3" failures="1" errors="0" '
            'skipped="1"/></testsuites>'
        )
        totals = inspect_junit(self.path)
        self.assertEqual(
            (totals.tests, totals.failures, totals.errors, totals.skipped), (5, 1, 0, 1)
        )

    def test_malformed_missing_zero_or_inconsistent_input_is_format_error(self) -> None:
        for value in (
            "not xml",
            '<testsuite tests="0" failures="0" errors="0" skipped="0"/>',
            '<testsuite tests="1" failures="1" errors="1" skipped="0"/>',
            '<testsuite tests="-1" failures="0" errors="0" skipped="0"/>',
        ):
            with self.subTest(value=value):
                self.write(value)
                with self.assertRaises(JunitFormatError):
                    inspect_junit(self.path, require_tests=True)
        with self.assertRaises(JunitFormatError):
            inspect_junit(self.path.with_name("missing.xml"))

    def test_limits_return_one_and_clean_suite_returns_zero(self) -> None:
        self.write('<testsuite tests="4" failures="0" errors="0" skipped="1"/>')
        self.assertEqual(
            main(
                [
                    str(self.path),
                    "--require-tests",
                    "--max-failures",
                    "0",
                    "--max-errors",
                    "0",
                    "--max-skips",
                    "0",
                ]
            ),
            1,
        )
        self.write('<testsuite tests="4" failures="0" errors="0" skipped="0"/>')
        self.assertEqual(main([str(self.path), "--require-tests"]), 0)


if __name__ == "__main__":
    unittest.main()
