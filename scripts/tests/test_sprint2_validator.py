from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
import unittest
import zipfile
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

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "scripts/evaluation/generate_sprint2_fixtures.py"
FIXTURE_NAMES = {
    "source-policy.md",
    "source-policy.txt",
    "source-policy.csv",
    "source-policy.pdf",
    "cross-page-table.pdf",
    "source-policy.docx",
    "source-policy.xlsx",
    "source-policy.pptx",
    "scanned-policy.pdf",
}


def category_assertions(category: str, case_id: str) -> tuple[dict[str, object], dict[str, object]]:
    expected: dict[str, object]
    if category == "parsing":
        expected = {"anchors": ["S2-A01"], "format": "txt", "min_segments": 1}
    elif category == "chunk_integrity":
        expected = {
            "ordered_anchors": ["S2-A05", "S2-A06"],
            "min_chunks": 1,
            "max_chunks": 10,
            "overlap_range": [80, 150],
            "required_location_fields": ["section"],
            "content_hash": "sha256",
        }
    elif category == "quality_score":
        expected = {
            "score_range": [0.0, 1.0],
            "monotonic_pair_id": case_id,
            "monotonic_relation": "gte",
        }
    elif category == "dedup":
        expected = {
            "dedup_relation": "exact",
            "scope": "same_tenant_kb",
            "should_match": True,
        }
    elif category == "parent_child":
        expected = {"no_orphan": True, "parent_retrievable": False, "min_children": 1}
    else:
        expected = {"error_code": "ocr_unavailable", "chunks": 0, "index_calls": 0}
    return expected, {"anchors": []}


def category_invocation(category: str) -> tuple[str, dict[str, object]]:
    if category == "parsing":
        return "parse_document", {}
    if category == "chunk_integrity":
        return "chunk_document", {"target_size": 700, "overlap": 120}
    if category == "quality_score":
        return "score_quality", {"profile": "complete"}
    if category == "dedup":
        return (
            "detect_duplicate",
            {"comparison_fixture": "docs/evaluation/fixtures/sprint2/source-policy.txt"},
        )
    if category == "parent_child":
        return "build_parent_child", {"parent_size": 1400, "child_size": 700}
    return "parse_document", {"ocr_engine": "unavailable"}


class Sprint2FixtureGenerationTests(unittest.TestCase):
    def _run(self, output: Path, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "uv",
                "run",
                "--project",
                str(ROOT / "apps/data-worker"),
                "python",
                str(GENERATOR),
                "--output",
                str(output),
                *extra,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def _inspect_scanned_pdf(self, path: Path) -> subprocess.CompletedProcess[str]:
        code = (
            "import pymupdf as fitz,sys; document=fitz.open(sys.argv[1]); "
            "print(len(''.join(page.get_text() for page in document)), "
            "sum(bool(page.get_images()) for page in document))"
        )
        return subprocess.run(
            [
                "uv",
                "run",
                "--project",
                str(ROOT / "apps/data-worker"),
                "python",
                "-c",
                code,
                str(path),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_generation_is_byte_stable_across_directories(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_result = self._run(Path(first))
            second_result = self._run(Path(second))

            self.assertEqual(first_result.returncode, 0, first_result.stderr)
            self.assertEqual(second_result.returncode, 0, second_result.stderr)
            self.assertEqual({path.name for path in Path(first).iterdir()}, FIXTURE_NAMES)
            self.assertEqual({path.name for path in Path(second).iterdir()}, FIXTURE_NAMES)
            first_hashes = {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in Path(first).iterdir()
            }
            second_hashes = {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in Path(second).iterdir()
            }
            self.assertEqual(first_hashes, second_hashes)

    def test_existing_different_bytes_require_explicit_replace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            self.assertEqual(self._run(output).returncode, 0)
            (output / "source-policy.txt").write_text("tampered", encoding="utf-8")

            refused = self._run(output)
            replaced = self._run(output, "--replace")

            self.assertEqual(refused.returncode, 2)
            self.assertIn("--replace", refused.stderr)
            self.assertEqual(replaced.returncode, 0, replaced.stderr)
            self.assertIn("S2-A01", (output / "source-policy.txt").read_text())

    def test_office_archives_and_scanned_pdf_are_deterministic_by_construction(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            result = self._run(output)

            self.assertEqual(result.returncode, 0, result.stderr)
            for name in ("source-policy.docx", "source-policy.xlsx", "source-policy.pptx"):
                with zipfile.ZipFile(output / name) as archive:
                    self.assertTrue(archive.infolist())
                    self.assertTrue(
                        all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in archive.infolist())
                    )
                    self.assertEqual(archive.namelist(), sorted(archive.namelist()))
            inspection = self._inspect_scanned_pdf(output / "scanned-policy.pdf")
            self.assertEqual(inspection.returncode, 0, inspection.stderr)
            self.assertEqual(inspection.stdout.strip(), "0 1")


def records_for(split: str) -> list[JsonlRecord]:
    records: list[JsonlRecord] = []
    index = 1
    for category, count in SPLIT_COUNTS[split].items():
        for _ in range(count):
            case_id = f"S2-{split[0].upper()}{index:02d}"
            expected, forbidden = category_assertions(category, case_id)
            operation, parameters = category_invocation(category)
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
                        "operation": operation,
                        "parameters": parameters,
                        "expected": expected,
                        "forbidden": forbidden,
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

    def test_category_expectations_reject_unknown_assertions(self) -> None:
        records = records_for("dev")
        records[0].value["expected"] = {
            "anchors": ["S2-A01"],
            "format": "pdf",
            "min_segments": 1,
            "unstable_internal_id": "forbidden",
        }

        reasons = [issue.reason for issue in validate_sprint2_records(records, "dev")]

        self.assertTrue(any("unknown expected field" in reason for reason in reasons))

    def test_category_parameters_and_operation_are_closed(self) -> None:
        records = records_for("dev")
        records[0].value["operation"] = "ingest_document"
        records[0].value["parameters"] = {"internal_parser_id": "unstable"}

        reasons = [issue.reason for issue in validate_sprint2_records(records, "dev")]

        self.assertTrue(any("operation" in reason for reason in reasons))
        self.assertTrue(any("unknown parameters field" in reason for reason in reasons))

    def test_category_parameters_require_contract_values(self) -> None:
        records = records_for("dev")
        target = next(record for record in records if record.value["category"] == "chunk_integrity")
        target.value["parameters"] = {"target_size": 499}

        reasons = [issue.reason for issue in validate_sprint2_records(records, "dev")]

        self.assertTrue(any("missing parameters field: overlap" in reason for reason in reasons))
        self.assertTrue(any("target_size" in reason for reason in reasons))

    def test_uuid_object_key_and_fixture_escape_are_rejected(self) -> None:
        records = records_for("validation")
        records[0].value["notes"] = "123e4567-e89b-42d3-a456-426614174000"
        records[0].value["parameters"] = {"object_key": "private/document.pdf"}
        records[0].value["fixture"] = "docs/evaluation/fixtures/elsewhere/source.pdf"

        reasons = [issue.reason for issue in validate_sprint2_records(records, "validation")]

        self.assertTrue(any("UUID" in reason for reason in reasons))
        self.assertTrue(any("object_key" in reason for reason in reasons))
        self.assertTrue(any("fixture" in reason for reason in reasons))

    def test_repository_assets_pass_cli_validation(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/validate_sprint2_data_engineering.py")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("30 cases", result.stdout)
        self.assertIn("dev=14, validation=8, final=8", result.stdout)


if __name__ == "__main__":
    unittest.main()
