from __future__ import annotations

import os

import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from core.config import Settings
from indexing.qdrant_lifecycle import QdrantLifecycle

TEST_QDRANT_URL = os.environ.get("TEST_QDRANT_URL")
if not TEST_QDRANT_URL:
    raise RuntimeError("TEST_QDRANT_URL is required for Qdrant lifecycle integration tests")

LOGICAL_ALIAS = "knowledgeos-bge-m3-current"
PHYSICAL_V1 = "knowledgeos-bge-m3-v1"
PHYSICAL_V2 = "knowledgeos-bge-m3-v2"
VECTOR_SIZE = 1024


@pytest.mark.asyncio
async def test_real_qdrant_initialization_switch_and_rollback() -> None:
    client = QdrantClient(url=TEST_QDRANT_URL)
    try:
        v1_settings = Settings(qdrant_url=TEST_QDRANT_URL)
        await QdrantLifecycle(v1_settings, client).initialize_alias()

        v1_catalog = await QdrantLifecycle(v1_settings, client).read_catalog()
        assert v1_catalog.alias_target == PHYSICAL_V1
        assert PHYSICAL_V1 in v1_catalog.physical_names
        assert LOGICAL_ALIAS not in v1_catalog.physical_names

        client.upsert(
            collection_name=LOGICAL_ALIAS,
            points=[
                PointStruct(
                    id=1,
                    vector=[1.0] + [0.0] * (VECTOR_SIZE - 1),
                    payload={"embedding_model_version": "bge-m3-v1"},
                )
            ],
            wait=True,
        )

        client.create_collection(
            collection_name=PHYSICAL_V2,
            vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
        )
        client.upsert(
            collection_name=PHYSICAL_V2,
            points=[
                PointStruct(
                    id=2,
                    vector=[0.0, 1.0] + [0.0] * (VECTOR_SIZE - 2),
                    payload={"embedding_model_version": "bge-m3-v2"},
                )
            ],
            wait=True,
        )

        v2_settings = Settings(
            qdrant_url=TEST_QDRANT_URL,
            qdrant_expected_physical_collection_name=PHYSICAL_V2,
            embedding_model_version="bge-m3-v2",
        )
        await QdrantLifecycle(v2_settings, client).switch_alias(PHYSICAL_V2)
        v2_catalog = await QdrantLifecycle(v2_settings, client).read_catalog()
        assert v2_catalog.alias_target == PHYSICAL_V2

        await QdrantLifecycle(v1_settings, client).switch_alias(PHYSICAL_V1)
        rollback_catalog = await QdrantLifecycle(v1_settings, client).read_catalog()
        assert rollback_catalog.alias_target == PHYSICAL_V1
        assert rollback_catalog.physical_names == frozenset({PHYSICAL_V1, PHYSICAL_V2})
        assert LOGICAL_ALIAS not in rollback_catalog.physical_names
    finally:
        client.close()
