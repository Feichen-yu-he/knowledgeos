from pathlib import Path

import pytest
from pydantic import ValidationError

from core.config import Settings

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_PATH = REPOSITORY_ROOT / "infra/compose/docker-compose.yml"


def test_qdrant_lifecycle_defaults_use_alias_and_explicit_v1_physical_name() -> None:
    settings = Settings()
    assert settings.qdrant_collection_name == "knowledgeos-bge-m3-current"
    assert settings.qdrant_expected_physical_collection_name == "knowledgeos-bge-m3-v1"
    assert settings.qdrant_expected_physical_collection_name == (
        f"knowledgeos-{settings.embedding_model_version}"
    )


@pytest.mark.parametrize(
    ("alias", "physical", "version"),
    [
        ("knowledgeos-bge-m3-current", "knowledgeos-bge-m3-v1", "bge-m3-v2"),
        ("knowledgeos-bge-m3-v1", "knowledgeos-bge-m3-v1", "bge-m3-v1"),
        ("knowledgeos-other-current", "knowledgeos-bge-m3-v1", "bge-m3-v1"),
        ("current", "knowledgeos-bge-m3-v1", "bge-m3-v1"),
    ],
)
def test_qdrant_lifecycle_rejects_inconsistent_names(
    alias: str, physical: str, version: str
) -> None:
    with pytest.raises(ValidationError):
        Settings(
            qdrant_collection_name=alias,
            qdrant_expected_physical_collection_name=physical,
            embedding_model_version=version,
        )


def test_compose_injects_the_three_lifecycle_values_into_init_and_worker() -> None:
    compose = COMPOSE_PATH.read_text(encoding="utf-8")
    expected_line = (
        "QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME: "
        "${QDRANT_EXPECTED_PHYSICAL_COLLECTION_NAME:-knowledgeos-bge-m3-v1}"
    )
    assert compose.count(expected_line) == 2
    assert (
        compose.count(
            "QDRANT_COLLECTION_NAME: "
            "${QDRANT_COLLECTION_NAME:-knowledgeos-bge-m3-current}"
        )
        >= 2
    )
    assert (
        compose.count(
            "EMBEDDING_MODEL_VERSION: ${EMBEDDING_MODEL_VERSION:-bge-m3-v1}"
        )
        >= 2
    )
