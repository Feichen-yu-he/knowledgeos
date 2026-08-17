import pytest
from qdrant_client.models import CreateAliasOperation, DeleteAliasOperation

from core.config import Settings
from core.errors import ProcessingError
from rebuild_collection import build_switch_operations, rebuild_collection, switch_alias


def test_switch_operations_delete_then_create_target() -> None:
    ops = build_switch_operations("knowledgeos-bge-m3-current", "knowledgeos-bge-m3-v2")
    assert isinstance(ops[0], DeleteAliasOperation)
    assert isinstance(ops[1], CreateAliasOperation)
    assert ops[1].create_alias.collection_name == "knowledgeos-bge-m3-v2"
    assert ops[1].create_alias.alias_name == "knowledgeos-bge-m3-current"


class FakeClient:
    def __init__(self, *, exists: bool = False) -> None:
        self._exists = exists
        self.alias_operations: list[list[object]] = []
        self.created: list[str] = []
        self.upserts: list[tuple[str, int]] = []

    def collection_exists(self, name: str) -> bool:
        return self._exists

    def create_collection(self, **kwargs: object) -> None:
        self.created.append(str(kwargs["collection_name"]))

    def upsert(self, *, collection_name: str, points: list, wait: bool) -> None:
        self.upserts.append((collection_name, len(points)))

    def count(self, name: str) -> object:
        total = sum(count for _, count in self.upserts)
        return type("CountResult", (), {"count": total})()

    def update_collection_aliases(self, change_aliases_operations: list[object]) -> None:
        self.alias_operations.append(change_aliases_operations)


async def test_switch_alias_points_at_target() -> None:
    client = FakeClient()
    await switch_alias("knowledgeos-bge-m3-current", "knowledgeos-bge-m3-v2", client)
    assert len(client.alias_operations) == 1
    ops = client.alias_operations[0]
    assert isinstance(ops[0], DeleteAliasOperation)
    assert ops[1].create_alias.collection_name == "knowledgeos-bge-m3-v2"


async def test_rollback_switches_back_to_old_collection() -> None:
    client = FakeClient()
    await switch_alias("knowledgeos-bge-m3-current", "knowledgeos-bge-m3-v1", client)
    assert client.alias_operations[0][1].create_alias.collection_name == "knowledgeos-bge-m3-v1"


async def test_rebuild_refuses_existing_collection() -> None:
    client = FakeClient(exists=True)
    with pytest.raises(ProcessingError, match="already exists"):
        await rebuild_collection(
            Settings(), new_collection_name="knowledgeos-bge-m3-v2", client=client
        )
