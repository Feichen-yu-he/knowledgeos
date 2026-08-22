"""Typed, environment-based application configuration."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. Values are loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "KnowledgeOS Backend"
    app_version: str = "0.1.0"
    app_env: str = "development"
    debug: bool = False
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"
    docs_enabled: bool = True
    allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    database_url: str = "postgresql+asyncpg://knowledgeos:knowledgeos@localhost:5432/knowledgeos"
    document_upload_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1)
    object_storage_endpoint_url: str = "http://localhost:9000"
    object_storage_access_key: SecretStr | None = None
    object_storage_secret_key: SecretStr | None = None
    object_storage_bucket: str = "knowledgeos-documents"
    object_storage_region: str = "us-east-1"
    object_storage_use_ssl: bool = False
    object_storage_tls_verify: bool = False
    redis_url: str = "redis://localhost:6379/0"
    ingestion_stream_name: str = "knowledgeos:ingestion:v1"
    ingestion_stream_max_len: int = Field(default=10_000, ge=1)
    ingestion_outbox_poll_seconds: float = Field(default=1, gt=0, le=60)
    ingestion_outbox_compensation_seconds: float = Field(default=60, ge=5, le=3600)
    ingestion_outbox_batch_size: int = Field(default=50, ge=1, le=500)
    ingestion_outbox_lease_seconds: float = Field(default=30, gt=0, le=300)
    ingestion_outbox_publish_timeout_seconds: float = Field(default=5, gt=0, le=120)
    ingestion_outbox_writeback_margin_seconds: float = Field(default=5, gt=0, le=60)
    ingestion_outbox_retry_base_seconds: float = Field(default=1, gt=0, le=300)
    ingestion_outbox_retry_max_seconds: float = Field(default=60, gt=0, le=3600)
    ingestion_outbox_republish_seconds: float = Field(default=60, ge=5, le=3600)
    object_write_reconciler_poll_seconds: float = Field(default=2, gt=0, le=60)
    object_write_reconciler_batch_size: int = Field(default=50, ge=1, le=500)
    object_write_reconciler_lease_seconds: float = Field(default=30, gt=0, le=300)
    object_write_reconciler_grace_seconds: float = Field(default=600, ge=60, le=86_400)
    object_write_reconciler_retry_base_seconds: float = Field(default=5, gt=0, le=300)
    object_write_reconciler_retry_max_seconds: float = Field(default=900, gt=0, le=86_400)
    object_write_reconciler_max_failures: int = Field(default=20, ge=1, le=1000)
    object_storage_operation_timeout_seconds: float = Field(default=10, gt=0, le=120)
    object_write_reconciler_writeback_margin_seconds: float = Field(default=5, gt=0, le=60)
    rag_service_base_url: str = "http://localhost:8100"
    rag_internal_service_token: SecretStr | None = None
    rag_service_timeout_seconds: float = Field(default=30, gt=0, le=120)
    rag_stream_timeout_seconds: float = Field(default=300, gt=0, le=600)
    # Fixed server-side retrieval configuration version sent to the internal
    # answers:stream endpoint; the RAG service rejects unknown versions.
    rag_retrieval_config_version: str = Field(default="v6", min_length=1, max_length=64)
    # The RAG service's pipeline version (RAG_PIPELINE_VERSION), recorded verbatim
    # on rag_runs. Distinct from retrieval_config_version (retrieval parameters).
    rag_pipeline_version: str = Field(default="v1", min_length=1, max_length=64)
    # Maximum number of already-persisted messages included as short-term history.
    rag_history_limit: int = Field(default=6, ge=1, le=8)
    retrieval_default_top_k: int = Field(default=8, ge=1, le=20)
    retrieval_max_top_k: int = Field(default=20, ge=1, le=100)
    retrieval_query_max_length: int = Field(default=2000, ge=1, le=20_000)
    # Cosine scores are bounded to [-1, 1]. This remains a server-owned policy value.
    retrieval_min_score: float = Field(default=0.55, ge=-1, le=1)
    auth_jwt_secret: SecretStr | None = None
    auth_jwt_algorithm: str = "HS256"
    auth_access_token_ttl_minutes: int = Field(default=30, ge=1, le=24 * 60)
    auth_cookie_name: str = "knowledgeos_access_token"
    auth_cookie_secure: bool = False
    auth_cookie_httponly: bool = True
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_cookie_domain: str | None = None

    @model_validator(mode="after")
    def require_http_only_auth_cookie(self) -> "Settings":
        """Disallow a configuration that would expose the access token to browser scripts."""
        if not self.auth_cookie_httponly:
            raise ValueError("AUTH_COOKIE_HTTPONLY must remain true")
        if self.retrieval_default_top_k > self.retrieval_max_top_k:
            raise ValueError("RETRIEVAL_DEFAULT_TOP_K must not exceed RETRIEVAL_MAX_TOP_K")
        if (
            self.ingestion_outbox_lease_seconds
            < self.ingestion_outbox_publish_timeout_seconds
            + self.ingestion_outbox_writeback_margin_seconds
        ):
            raise ValueError(
                "ingestion outbox lease must exceed publish timeout by the writeback margin"
            )
        if self.ingestion_outbox_retry_base_seconds > self.ingestion_outbox_retry_max_seconds:
            raise ValueError("ingestion outbox retry base must not exceed retry max")
        object_write_operation_budget = (
            2 * self.object_storage_operation_timeout_seconds
            + self.object_write_reconciler_writeback_margin_seconds
        )
        if self.object_write_reconciler_lease_seconds < object_write_operation_budget:
            raise ValueError(
                "object write reconciler lease must cover delete, readback, and the "
                "writeback margin"
            )
        if self.object_write_reconciler_grace_seconds < object_write_operation_budget:
            raise ValueError(
                "object write reconciler grace must cover the maximum in-flight writer budget"
            )
        if (
            self.object_write_reconciler_retry_base_seconds
            > self.object_write_reconciler_retry_max_seconds
        ):
            raise ValueError("object write reconciler retry base must not exceed retry max")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached settings for the current process."""
    return Settings()
