"""One-shot object-storage ↔ database drift sync (P1-4).

The sync command is a single invocation (no resident cron): it lists the object
store, loads the active documents, classifies drift via
:func:`processing.sync.detect_changes`, and reports added / modified / deleted
objects.  It never mutates data by default; re-processing a changed document
remains an explicit downstream action.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import select

from core.config import Settings, get_settings
from core.logging import configure_logging
from processing.sync import detect_changes
from repositories.database import DocumentRecord, DocumentStatus, make_repository
from storage.object_storage import ObjectStorage

logger = logging.getLogger(__name__)


async def run_sync(
    settings: Settings,
    *,
    prefix: str = "tenants/",
    repository_factory: Callable[[str], tuple[Any, Any]] = make_repository,
    storage_factory: Callable[[Settings], ObjectStorage] = ObjectStorage,
) -> dict[str, object]:
    """Detect drift and return ``{objects, documents, added, modified, deleted}``.

    Content hashes are SHA-256 of the object body, matching ``documents.checksum``
    (the object store's ETag is MD5 and would always mismatch).
    """
    repository, engine = repository_factory(settings.database_url)
    try:
        storage = storage_factory(settings)
        object_keys = [key for key, _ in await storage.list_objects(prefix)]
        objects: dict[str, str] = {}
        for key in object_keys:
            content = await storage.download(key)
            objects[key] = hashlib.sha256(content).hexdigest()
        async with repository.session_factory() as session:
            rows = await session.execute(
                select(DocumentRecord.object_key, DocumentRecord.checksum).where(
                    DocumentRecord.status != DocumentStatus.DELETED,
                )
            )
            documents = {
                object_key: checksum
                for object_key, checksum in rows
                if object_key.startswith(prefix)
            }
        changes = detect_changes(objects, documents)
        return {
            "objects": len(objects),
            "documents": len(documents),
            "added": changes.added,
            "modified": changes.modified,
            "deleted": changes.deleted,
        }
    finally:
        await engine.dispose()


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Detect object-store vs database drift")
    parser.add_argument("--prefix", default="tenants/", help="Object key prefix to scan")
    args = parser.parse_args()
    result = asyncio.run(run_sync(get_settings(), prefix=args.prefix))
    added = result["added"]
    modified = result["modified"]
    deleted = result["deleted"]
    print(
        "sync complete: "
        f"objects={result['objects']} documents={result['documents']} "
        f"added={len(added)} modified={len(modified)} deleted={len(deleted)}"
    )
    for label, keys in (("added", added), ("modified", modified), ("deleted", deleted)):
        for key in keys:
            print(f"  {label}: {key}")


if __name__ == "__main__":
    main()
