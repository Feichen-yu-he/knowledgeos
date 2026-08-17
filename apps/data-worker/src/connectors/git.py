"""Shallow-clone Git connector producing ``ParsedDocument`` for text files.

MVP scope: only ``.md`` / ``.markdown`` / ``.txt`` files are turned into documents;
source code and binary files are skipped.  Each file becomes one ``ParsedDocument``
with ``title`` = the repository-relative path, ``section_path`` = the directory
path, and source markers ``source_type="connector"`` / ``source_object_id`` = the
relative path.  Text extraction reuses :func:`parsers.document_parser.parse_document`.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from core.errors import ProcessingError
from parsers.document_parser import parse_document
from parsers.models import ParsedDocument, ParsedSegment

TEXT_SUFFIXES = {".md", ".markdown", ".txt"}
_MARKDOWN_SUFFIXES = {".md", ".markdown"}


class GitConnector:
    def __init__(self, repo_url: str, branch: str = "main", *, workdir: Path | None = None) -> None:
        self.repo_url = repo_url
        self.branch = branch
        self._workdir = workdir

    async def discover(self) -> list[str]:
        clone_dir = self._clone()
        try:
            return [path.relative_to(clone_dir).as_posix() for path in self._text_files(clone_dir)]
        finally:
            self._cleanup(clone_dir)

    async def fetch(self) -> list[ParsedDocument]:
        clone_dir = self._clone()
        try:
            return [self._to_document(path, clone_dir) for path in self._text_files(clone_dir)]
        finally:
            self._cleanup(clone_dir)

    def _clone(self) -> Path:
        target = (
            Path(tempfile.mkdtemp(prefix="knowledgeos-git-"))
            if self._workdir is None
            else self._workdir
        )
        try:
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    self.branch,
                    self.repo_url,
                    str(target),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        except (subprocess.CalledProcessError, OSError) as error:
            raise ProcessingError("connector_failed", "git clone failed") from error
        return target

    def _text_files(self, clone_dir: Path) -> list[Path]:
        return sorted(
            path
            for path in clone_dir.rglob("*")
            if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES and ".git" not in path.parts
        )

    def _to_document(self, file_path: Path, clone_dir: Path) -> ParsedDocument:
        relative = file_path.relative_to(clone_dir).as_posix()
        mime_type = (
            "text/markdown" if file_path.suffix.lower() in _MARKDOWN_SUFFIXES else "text/plain"
        )
        parsed = parse_document(
            content=file_path.read_bytes(), mime_type=mime_type, filename=file_path.name
        )
        directory = Path(relative).parent
        dir_parts = [] if str(directory) == "." else list(directory.parts)
        segments = [
            ParsedSegment(
                text=segment.text,
                title=segment.title,
                section_path=dir_parts,
                page_number=segment.page_number,
            )
            for segment in parsed.segments
        ]
        return ParsedDocument(
            segments=segments,
            title=relative,
            source_type="connector",
            source_object_id=relative,
        )

    def _cleanup(self, clone_dir: Path) -> None:
        if self._workdir is None:
            shutil.rmtree(clone_dir, ignore_errors=True)
