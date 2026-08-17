"""Object-storage vs database drift detection for the sync command (P1-4).

The sync command is a one-shot trigger (no resident cron): it compares the object
store's current object set against the database's active documents and classifies
every difference as added / modified / deleted.  The classification is a pure
function so it can be tested without any infrastructure.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class SyncChanges:
    """Three-way drift classification between object store and database."""

    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)


def detect_changes(objects: dict[str, str], documents: dict[str, str]) -> SyncChanges:
    """Classify drift between two ``object_key -> content_hash`` maps.

    ``objects`` holds the object store's current objects; ``documents`` holds the
    database's active (ready + current) documents.  ``added`` are objects with no
    database record, ``modified`` are objects whose hash differs from the stored
    checksum, and ``deleted`` are database records whose object is gone.
    """
    added = [key for key in objects if key not in documents]
    modified = [key for key in objects if key in documents and objects[key] != documents[key]]
    deleted = [key for key in documents if key not in objects]
    return SyncChanges(added=added, modified=modified, deleted=deleted)
