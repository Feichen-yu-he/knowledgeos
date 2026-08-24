from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.evaluation.jsonl import AssetValidationError
from scripts.evaluation.manifest import validate_manifest
from scripts.freeze_evaluation_manifest import ManifestFreezeError, build_manifest, write_manifest

ROOT = Path(__file__).resolve().parents[2]


class ManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary_directory.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.email", "evaluation@example.invalid"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.repo), "config", "user.name", "Evaluation Tests"],
            check=True,
        )
        evaluation = self.repo / "docs/evaluation"
        fixtures = evaluation / "fixtures/sprint2"
        fixtures.mkdir(parents=True)
        self.dataset = evaluation / "sprint2-data-engineering-dev-v1.jsonl"
        self.fixture = fixtures / "source.txt"
        self.dataset.write_text('{"id":"S2-D01"}\n', encoding="utf-8")
        self.fixture.write_bytes(b"fixture\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "assets"], check=True)
        self.frozen_commit = self.git("rev-parse", "HEAD")
        self.manifest_path = evaluation / "evaluation-manifest-v1.json"
        self.write_manifest(
            sorted(
                [self.entry(self.dataset, "dataset"), self.entry(self.fixture, "fixture")],
                key=lambda entry: str(entry["path"]),
            )
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def entry(self, path: Path, kind: str) -> dict[str, object]:
        data = path.read_bytes()
        return {
            "sprint": 2,
            "name": "sprint2-data-engineering",
            "version": "v1",
            "split": "dev" if kind == "dataset" else "all",
            "path": path.relative_to(self.repo).as_posix(),
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "status": "frozen",
            "kind": kind,
        }

    def write_manifest(self, entries: list[dict[str, object]]) -> None:
        self.manifest_path.write_text(
            json.dumps(
                {
                    "manifest_version": "1",
                    "frozen_at": "2026-08-22T00:00:00Z",
                    "frozen_commit": self.frozen_commit,
                    "datasets": entries,
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    def test_valid_manifest_checks_current_and_frozen_bytes(self) -> None:
        manifest = validate_manifest(self.repo, self.manifest_path)

        self.assertEqual(manifest.frozen_commit, self.frozen_commit)
        self.assertEqual(len(manifest.datasets), 2)

    def test_wrong_hash_and_byte_count_fail(self) -> None:
        entries = [self.entry(self.dataset, "dataset"), self.entry(self.fixture, "fixture")]
        entries[0]["bytes"] = 1
        entries[0]["sha256"] = "0" * 64
        self.write_manifest(entries)

        with self.assertRaises(AssetValidationError) as raised:
            validate_manifest(self.repo, self.manifest_path)

        self.assertIn("byte length", str(raised.exception))
        self.assertIn("SHA-256", str(raised.exception))

    def test_entries_must_be_sorted_by_path(self) -> None:
        entries = sorted(
            [self.entry(self.dataset, "dataset"), self.entry(self.fixture, "fixture")],
            key=lambda entry: str(entry["path"]),
            reverse=True,
        )
        self.write_manifest(entries)

        with self.assertRaisesRegex(AssetValidationError, "sorted by path"):
            validate_manifest(self.repo, self.manifest_path)

    def test_invalid_entry_metadata_fails(self) -> None:
        entries = sorted(
            [self.entry(self.dataset, "dataset"), self.entry(self.fixture, "fixture")],
            key=lambda entry: str(entry["path"]),
        )
        entries[0]["name"] = "Invalid Name"
        entries[0]["version"] = "latest"
        self.write_manifest(entries)

        with self.assertRaises(AssetValidationError) as raised:
            validate_manifest(self.repo, self.manifest_path)

        self.assertIn("name", str(raised.exception))
        self.assertIn("version", str(raised.exception))

    def test_invalid_frozen_timestamp_fails(self) -> None:
        value = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        value["frozen_at"] = "2026-02-30T00:00:00Z"
        self.manifest_path.write_text(json.dumps(value) + "\n", encoding="utf-8")

        with self.assertRaisesRegex(AssetValidationError, "calendar timestamp"):
            validate_manifest(self.repo, self.manifest_path)

    def test_unregistered_asset_fails(self) -> None:
        (self.repo / "docs/evaluation/unregistered.jsonl").write_text("{}\n", encoding="utf-8")

        with self.assertRaisesRegex(AssetValidationError, "unregistered evaluation asset"):
            validate_manifest(self.repo, self.manifest_path)

    def test_path_traversal_fails(self) -> None:
        entries = [self.entry(self.dataset, "dataset"), self.entry(self.fixture, "fixture")]
        entries[0]["path"] = "docs/evaluation/../outside.jsonl"
        self.write_manifest(entries)

        with self.assertRaisesRegex(AssetValidationError, "normalized repository-relative"):
            validate_manifest(self.repo, self.manifest_path)

    def test_symlink_fixture_escape_fails(self) -> None:
        outside = self.repo.parent / f"{self.repo.name}-outside.txt"
        outside.write_text("outside\n", encoding="utf-8")
        link = self.repo / "docs/evaluation/fixtures/sprint2/outside.txt"
        link.symlink_to(outside)
        entries = sorted(
            [
                self.entry(self.dataset, "dataset"),
                self.entry(self.fixture, "fixture"),
                self.entry(link, "fixture"),
            ],
            key=lambda entry: str(entry["path"]),
        )
        self.write_manifest(entries)

        try:
            with self.assertRaisesRegex(AssetValidationError, "symbolic link"):
                validate_manifest(self.repo, self.manifest_path)
        finally:
            outside.unlink()

    def test_bytes_changed_since_frozen_commit_fail(self) -> None:
        self.dataset.write_text('{"id":"S2-D02"}\n', encoding="utf-8")
        entries = [self.entry(self.dataset, "dataset"), self.entry(self.fixture, "fixture")]
        self.write_manifest(entries)

        with self.assertRaisesRegex(AssetValidationError, "differs from frozen commit"):
            validate_manifest(self.repo, self.manifest_path)

    def test_uppercase_hash_fails_validation(self) -> None:
        entries = sorted(
            [self.entry(self.dataset, "dataset"), self.entry(self.fixture, "fixture")],
            key=lambda entry: str(entry["path"]),
        )
        entries[0]["sha256"] = str(entries[0]["sha256"]).upper()
        self.write_manifest(entries)

        with self.assertRaisesRegex(AssetValidationError, "lowercase hex"):
            validate_manifest(self.repo, self.manifest_path)

    def test_generator_rejects_invalid_and_non_ancestor_commits(self) -> None:
        with self.assertRaisesRegex(ManifestFreezeError, "40 lowercase"):
            build_manifest(self.repo, "not-a-sha", "2026-08-22T00:00:00Z")
        tree = self.git("rev-parse", "HEAD^{tree}")
        orphan = subprocess.run(
            ["git", "-C", str(self.repo), "commit-tree", tree],
            input="orphan\n",
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        with self.assertRaisesRegex(ManifestFreezeError, "ancestor"):
            build_manifest(self.repo, orphan, "2026-08-22T00:00:00Z")

    def test_generator_rejects_dirty_registered_asset(self) -> None:
        self.dataset.write_text('{"id":"S2-D02"}\n', encoding="utf-8")

        with self.assertRaisesRegex(ManifestFreezeError, "frozen commit"):
            build_manifest(self.repo, self.frozen_commit, "2026-08-22T00:00:00Z")

    def test_generator_rejects_symlink_and_zero_byte_fixture(self) -> None:
        link = self.fixture.parent / "linked.txt"
        link.symlink_to(self.fixture)
        with self.assertRaisesRegex(ManifestFreezeError, "symbolic link"):
            build_manifest(self.repo, self.frozen_commit, "2026-08-22T00:00:00Z")
        link.unlink()
        empty = self.fixture.parent / "empty.txt"
        empty.touch()

        with self.assertRaisesRegex(ManifestFreezeError, "zero-byte"):
            build_manifest(self.repo, self.frozen_commit, "2026-08-22T00:00:00Z")

    def test_generator_output_is_stable_and_lowercase(self) -> None:
        first = build_manifest(self.repo, self.frozen_commit, "2026-08-22T00:00:00Z")
        second = build_manifest(self.repo, self.frozen_commit, "2026-08-22T00:00:00Z")
        first_path = self.repo / "first.json"
        second_path = self.repo / "second.json"
        write_manifest(first_path, first)
        write_manifest(second_path, second)

        self.assertEqual(first_path.read_bytes(), second_path.read_bytes())
        self.assertEqual(first, second)
        for entry in first["datasets"]:
            digest = entry["sha256"]
            self.assertEqual(digest, digest.lower())
            self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_repository_manifest_rebuild_is_byte_identical(self) -> None:
        path = ROOT / "docs/evaluation/evaluation-manifest-v1.json"
        stored = json.loads(path.read_text(encoding="utf-8"))
        rebuilt = build_manifest(ROOT, stored["frozen_commit"], stored["frozen_at"])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / path.name
            write_manifest(output, rebuilt)

            self.assertEqual(output.read_bytes(), path.read_bytes())
        validate_manifest(ROOT, path)


if __name__ == "__main__":
    unittest.main()
