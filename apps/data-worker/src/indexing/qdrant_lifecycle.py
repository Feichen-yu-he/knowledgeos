"""Fail-closed validation for the runtime Qdrant alias and its target collection."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from qdrant_client import QdrantClient
from qdrant_client.models import (
    CreateAlias,
    CreateAliasOperation,
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    VectorParams,
)

from core.config import Settings
from core.errors import ProcessingError
from embedding.bge_m3 import VECTOR_SIZE


@dataclass(frozen=True)
class CatalogState:
    alias_target: str | None
    physical_names: frozenset[str]


@dataclass(frozen=True)
class CollectionStats:
    total_points: int
    version_points: int | None


class QdrantLifecycle:
    def __init__(self, settings: Settings, client: QdrantClient) -> None:
        self.settings = settings
        self.client = client

    async def read_catalog(self, *, error_code: str = "indexing_failed") -> CatalogState:
        try:
            aliases = await asyncio.to_thread(self.client.get_aliases)
            collections = await asyncio.to_thread(self.client.get_collections)
        except Exception as error:
            raise ProcessingError(
                error_code, "Qdrant Alias and collection catalog is unavailable"
            ) from error
        alias_target = next(
            (
                item.collection_name
                for item in aliases.aliases
                if item.alias_name == self.settings.qdrant_collection_name
            ),
            None,
        )
        return CatalogState(
            alias_target=alias_target,
            physical_names=frozenset(item.name for item in collections.collections),
        )

    async def validate_physical(
        self,
        collection_name: str,
        *,
        expected_version: str | None,
        error_code: str = "indexing_failed",
    ) -> CollectionStats:
        try:
            info = await asyncio.to_thread(self.client.get_collection, collection_name)
        except Exception as error:
            raise ProcessingError(
                error_code, "Qdrant physical collection schema is unavailable"
            ) from error

        params = info.config.params.vectors
        if (
            not isinstance(params, VectorParams)
            or params.size != VECTOR_SIZE
            or params.distance != Distance.COSINE
        ):
            raise ProcessingError(
                error_code, "Qdrant collection must use one 1024-dimensional cosine vector"
            )

        try:
            total_points = (
                await asyncio.to_thread(self.client.count, collection_name, exact=True)
            ).count
            if expected_version is None:
                return CollectionStats(total_points=total_points, version_points=None)
            version_points = (
                await asyncio.to_thread(
                    self.client.count,
                    collection_name,
                    count_filter=Filter(
                        must=[
                            FieldCondition(
                                key="embedding_model_version",
                                match=MatchValue(value=expected_version),
                            )
                        ]
                    ),
                    exact=True,
                )
            ).count
        except Exception as error:
            raise ProcessingError(
                error_code, "Qdrant physical collection point counts are unavailable"
            ) from error

        if total_points > 0 and version_points != total_points:
            raise ProcessingError(
                error_code,
                "Qdrant collection payload version does not match expected embedding model version",
            )
        return CollectionStats(total_points=total_points, version_points=version_points)

    async def validate_runtime_alias(self) -> CollectionStats:
        catalog = await self.read_catalog()
        alias_name = self.settings.qdrant_collection_name
        expected_physical_name = self.settings.qdrant_expected_physical_collection_name

        if alias_name in catalog.physical_names:
            raise ProcessingError(
                "indexing_failed",
                f"Qdrant physical collection must not use logical Alias name {alias_name}",
            )
        if catalog.alias_target is None:
            raise ProcessingError("indexing_failed", "Qdrant Alias is missing")
        if catalog.alias_target != expected_physical_name:
            raise ProcessingError(
                "indexing_failed", "Qdrant Alias target must equal configured physical collection"
            )
        if catalog.alias_target not in catalog.physical_names:
            raise ProcessingError(
                "indexing_failed", "Qdrant Alias target is missing from physical catalog"
            )
        return await self.validate_physical(
            expected_physical_name,
            expected_version=self.settings.embedding_model_version,
        )

    async def initialize_alias(self) -> None:
        """Create the initial physical collection and Alias, but never repair conflicts."""
        catalog = await self.read_catalog()
        alias_name = self.settings.qdrant_collection_name
        expected_physical_name = self.settings.qdrant_expected_physical_collection_name

        if alias_name in catalog.physical_names:
            raise ProcessingError(
                "indexing_failed",
                f"Qdrant physical collection must not use logical Alias name {alias_name}",
            )
        if catalog.alias_target is not None:
            if catalog.alias_target != expected_physical_name:
                raise ProcessingError(
                    "indexing_failed",
                    "Qdrant Alias target must equal configured physical collection",
                )
            if catalog.alias_target not in catalog.physical_names:
                raise ProcessingError(
                    "indexing_failed", "Qdrant Alias target is missing from physical catalog"
                )
            await self.validate_physical(
                expected_physical_name,
                expected_version=self.settings.embedding_model_version,
            )
            return

        if expected_physical_name not in catalog.physical_names:
            try:
                await asyncio.to_thread(
                    self.client.create_collection,
                    collection_name=expected_physical_name,
                    vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
                )
            except Exception as error:
                raise ProcessingError(
                    "indexing_failed", "Qdrant initial collection and Alias could not be created"
                ) from error

        await self.validate_physical(
            expected_physical_name,
            expected_version=self.settings.embedding_model_version,
        )
        try:
            await asyncio.to_thread(
                self.client.update_collection_aliases,
                change_aliases_operations=[
                    CreateAliasOperation(
                        create_alias=CreateAlias(
                            collection_name=expected_physical_name,
                            alias_name=alias_name,
                        )
                    )
                ],
            )
        except Exception as error:
            raise ProcessingError(
                "indexing_failed", "Qdrant initial collection and Alias could not be created"
            ) from error

        readback = await self.read_catalog()
        if readback.alias_target != expected_physical_name:
            raise ProcessingError(
                "indexing_failed",
                "Qdrant Alias readback does not match configured physical collection",
            )
