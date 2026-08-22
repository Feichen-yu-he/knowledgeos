from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.evaluation.git_state import (
    EvaluationConfigurationError,
    capture_git_state,
    read_file_at_commit,
)


class GitStateTests(unittest.TestCase):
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
        (self.repo / "asset.txt").write_text("frozen\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "asset.txt"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "freeze"], check=True)
        self.commit = subprocess.run(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_capture_git_state_records_exact_clean_head(self) -> None:
        state = capture_git_state(self.repo, requested_commit=self.commit, require_clean=True)

        self.assertEqual(state.commit, self.commit)
        self.assertFalse(state.dirty)

    def test_requested_commit_must_equal_head(self) -> None:
        with self.assertRaisesRegex(EvaluationConfigurationError, "requested commit"):
            capture_git_state(self.repo, requested_commit="0" * 40)

    def test_require_clean_rejects_untracked_and_modified_files(self) -> None:
        (self.repo / "untracked.txt").write_text("dirty\n", encoding="utf-8")

        with self.assertRaisesRegex(EvaluationConfigurationError, "dirty"):
            capture_git_state(self.repo, require_clean=True)

    def test_read_file_at_commit_returns_raw_bytes(self) -> None:
        self.assertEqual(read_file_at_commit(self.repo, self.commit, "asset.txt"), b"frozen\n")


if __name__ == "__main__":
    unittest.main()
