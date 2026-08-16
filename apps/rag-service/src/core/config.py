"""Typed configuration for the isolated internal retrieval service."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings intentionally exclude browser authentication and database configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "KnowledgeOS RAG Service"
    app_version: str = "0.1.0"
    log_level: str = "INFO"
    docs_enabled: bool = True
    rag_internal_service_token: SecretStr = SecretStr("")
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_name: str = "knowledgeos-bge-m3-v1"
    embedding_model_name: str = "BAAI/bge-m3"
    embedding_model_version: str = "bge-m3-v1"
    embedding_cache_dir: str = "/var/lib/knowledgeos/models"
    embedding_device: str = "cpu"
    embedding_normalize: bool = True
    embedding_max_sequence_length: int = Field(default=8192, ge=1, le=8192)
    query_max_length: int = Field(default=2000, ge=1, le=20_000)
    retrieval_default_top_k: int = Field(default=8, ge=1, le=20)
    retrieval_max_top_k: int = Field(default=20, ge=1, le=20)

    @model_validator(mode="after")
    def validate_collection_version_and_limits(self) -> Settings:
        """Keep each configured version bound to its dedicated collection name."""
        expected_collection = f"knowledgeos-{self.embedding_model_version}"
        if self.qdrant_collection_name != expected_collection:
            raise ValueError(
                "QDRANT_COLLECTION_NAME must equal "
                f"{expected_collection!r} for EMBEDDING_MODEL_VERSION"
            )
        if self.retrieval_default_top_k > self.retrieval_max_top_k:
            raise ValueError("RETRIEVAL_DEFAULT_TOP_K must not exceed RETRIEVAL_MAX_TOP_K")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
