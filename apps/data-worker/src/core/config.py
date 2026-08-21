"""Environment-backed worker configuration."""

from __future__ import annotations

import os
import socket
from functools import lru_cache
from typing import Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings kept separate from the API process but compatible with its defaults."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+asyncpg://knowledgeos:knowledgeos@localhost:5432/knowledgeos"
    redis_url: str = "redis://127.0.0.1:6380/0"
    ingestion_stream_name: str = "knowledgeos:ingestion:v1"
    ingestion_consumer_group: str = "data-workers"
    ingestion_consumer_name: str | None = None
    worker_poll_block_ms: int = Field(default=5000, ge=1)
    worker_batch_size: int = Field(default=10, ge=1, le=100)
    worker_pending_claim_idle_ms: int = Field(default=300_000, ge=1_000)
    worker_processing_heartbeat_ms: int = Field(default=10_000, ge=1_000)
    worker_running_recovery_after_seconds: int = Field(default=300, ge=1)
    worker_redis_nogroup_max_attempts: int = Field(default=3, ge=1, le=20)
    worker_redis_nogroup_backoff_ms: int = Field(default=250, ge=1, le=60_000)
    document_processing_max_retries: int = Field(default=3, ge=0)
    chunk_target_size: int = Field(default=700, ge=500, le=800)
    chunk_overlap: int = Field(default=120, ge=80, le=150)
    # SimHash near-duplicate Hamming-distance threshold (decision E4).
    # Empirical: "one word changed" ≈ 5, "completely different" ≈ 37.
    dedup_threshold: int = Field(default=5, ge=0, le=64)
    object_storage_endpoint_url: str = "http://localhost:9000"
    object_storage_access_key: SecretStr | None = None
    object_storage_secret_key: SecretStr | None = None
    object_storage_bucket: str = "knowledgeos-documents"
    object_storage_region: str = "us-east-1"
    object_storage_use_ssl: bool = False
    object_storage_tls_verify: bool = False
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_name: str = "knowledgeos-bge-m3-current"
    qdrant_expected_physical_collection_name: str = "knowledgeos-bge-m3-v1"
    embedding_model_name: str = "BAAI/bge-m3"
    embedding_model_version: str = "bge-m3-v1"
    embedding_cache_dir: str = "/var/lib/knowledgeos/models"
    embedding_device: str = "cpu"
    embedding_batch_size: int = Field(default=8, ge=1, le=256)
    embedding_normalize: bool = True
    embedding_max_sequence_length: int = Field(default=8192, ge=1, le=8192)
    qdrant_upsert_batch_size: int = Field(default=64, ge=1, le=1000)
    # Second-stage reranker prewarm: model-init downloads it into the shared model cache.
    reranker_model_name: str = "BAAI/bge-reranker-v2-m3"
    reranker_device: str = "cpu"
    reranker_max_length: int = Field(default=512, ge=64, le=4096)

    @model_validator(mode="after")
    def validate_qdrant_lifecycle_names(self) -> Self:
        expected = f"knowledgeos-{self.embedding_model_version}"
        if self.qdrant_collection_name != "knowledgeos-bge-m3-current":
            raise ValueError("Qdrant logical Alias must be knowledgeos-bge-m3-current")
        if self.qdrant_expected_physical_collection_name != expected:
            raise ValueError("Qdrant expected physical collection must match embedding version")
        if self.qdrant_collection_name == self.qdrant_expected_physical_collection_name:
            raise ValueError("Qdrant logical Alias and physical collection must differ")
        return self

    @property
    def consumer_name(self) -> str:
        return self.ingestion_consumer_name or f"{socket.gethostname()}-{os.getpid()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
