from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from qdrant_client.models import Distance, VectorParams

from clients.qdrant import QdrantVectorClient, build_retrieval_filter
from core.config import Settings
from core.errors import RetrievalError


class Client:
    def __init__(self, exists: bool, vectors: object | None = None) -> None:
        self.exists = exists
        self.vectors = vectors

    def collection_exists(self, _collection: str) -> bool:
        return self.exists

    def get_collection(self, _collection: str) -> object:
        return SimpleNamespace(config=SimpleNamespace(params=SimpleNamespace(vectors=self.vectors)))


def settings() -> Settings:
    return Settings(rag_internal_service_token="test")


def test_filter_has_non_optional_tenant_scope_ready_and_embedding_version() -> None:
    tenant_id = uuid4()
    knowledge_base_ids = [uuid4(), uuid4()]
    filter_ = build_retrieval_filter(
        tenant_id=tenant_id,
        knowledge_base_ids=knowledge_base_ids,
        embedding_model_version="bge-m3-v1",
    )
    conditions = {condition.key: condition.match for condition in filter_.must}
    assert str(conditions["tenant_id"].value) == str(tenant_id)
    assert set(conditions["knowledge_base_id"].any) == {str(value) for value in knowledge_base_ids}
    assert conditions["document_status"].value == "ready"
    assert conditions["embedding_model_version"].value == "bge-m3-v1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exists,vectors,error",
    [
        (False, None, "is missing"),
        (True, VectorParams(size=384, distance=Distance.COSINE), "dimension must be 1024"),
        (True, VectorParams(size=1024, distance=Distance.DOT), "distance must be Cosine"),
    ],
)
async def test_invalid_collection_refuses_service_startup(exists, vectors, error: str) -> None:
    with pytest.raises(RetrievalError, match=error):
        await QdrantVectorClient(settings(), client=Client(exists, vectors)).validate_collection()
