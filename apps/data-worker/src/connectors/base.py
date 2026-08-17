"""Connector abstraction: the unified ingestion entry for external sources.

A connector discovers and fetches external documents into the worker's unified
:class:`parsers.models.ParsedDocument` representation, after which the existing
ingestion pipeline (quality, fingerprint, chunk, embed, index) takes over.  The
connector never re-implements downstream processing.
"""

from __future__ import annotations

from typing import Protocol

from parsers.models import ParsedDocument


class Connector(Protocol):
    """Discover and fetch external documents as unified ``ParsedDocument`` objects."""

    async def discover(self) -> list[str]:
        """Return the ``source_object_id`` markers of what can be fetched."""
        ...

    async def fetch(self) -> list[ParsedDocument]:
        """Pull every discovered document into ``ParsedDocument`` objects."""
        ...
