"""Typed configuration for the isolated internal retrieval service."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from retrieval.prompts import PROMPT_VERSIONS

SUPPORTED_LLM_PROVIDERS = frozenset({"deepseek"})


class Settings(BaseSettings):
    """Settings intentionally exclude browser authentication and business database writes."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "KnowledgeOS RAG Service"
    app_version: str = "0.1.0"
    log_level: str = "INFO"
    docs_enabled: bool = True
    rag_internal_service_token: SecretStr = SecretStr("")
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_name: str = "knowledgeos-bge-m3-current"
    embedding_model_name: str = "BAAI/bge-m3"
    embedding_model_version: str = "bge-m3-v1"
    embedding_cache_dir: str = "/var/lib/knowledgeos/models"
    embedding_device: str = "cpu"
    embedding_normalize: bool = True
    embedding_max_sequence_length: int = Field(default=8192, ge=1, le=8192)
    query_max_length: int = Field(default=2000, ge=1, le=20_000)
    retrieval_default_top_k: int = Field(default=8, ge=1, le=20)
    retrieval_max_top_k: int = Field(default=20, ge=1, le=20)

    # --- Second stage: hybrid retrieval / reranking / generation ---
    rag_database_url: str = ""
    keyword_retrieval_top_k: int = Field(default=40, ge=1, le=200)
    keyword_query_max_tokens: int = Field(default=32, ge=1, le=128)
    vector_retrieval_top_k: int = Field(default=40, ge=1, le=200)
    rrf_k: int = Field(default=60, ge=1, le=1000)
    hybrid_candidate_limit: int = Field(default=60, ge=1, le=200)
    reranker_enabled: bool = True
    reranker_model_name: str = "BAAI/bge-reranker-v2-m3"
    reranker_model_version: str = "bge-reranker-v2-m3"
    reranker_device: str = "cpu"
    reranker_batch_size: int = Field(default=16, ge=1, le=128)
    reranker_max_length: int = Field(default=512, ge=64, le=4096)
    reranker_top_k: int = Field(default=8, ge=1, le=50)
    rerank_candidate_limit: int = Field(default=16, ge=4, le=50)
    parent_context_max_tokens: int = Field(default=1200, ge=0, le=8192)
    evidence_min_score: float = Field(default=0.35, ge=0.0, le=1.0)
    sensitive_evidence_min_score: float = Field(default=0.55, ge=0.0, le=1.0)
    clarification_min_score: float = Field(default=0.15, ge=0.0, le=1.0)
    context_max_evidence: int = Field(default=5, ge=1, le=8)
    context_max_tokens: int = Field(default=6000, ge=1, le=32_768)
    context_history_max_evidence: int = Field(default=3, ge=0, le=8)
    prompt_version: str = "v1"
    query_rewrite_prompt_version: str = "v1"
    rag_pipeline_version: str = "v1"
    retrieval_config_version: str = "v6"
    llm_provider: str = "deepseek"
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "deepseek-chat"
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    llm_max_output_tokens: int = Field(default=1024, ge=64, le=8192)
    llm_query_rewrite_max_tokens: int = Field(default=256, ge=64, le=1024)
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_history_max_messages: int = Field(default=6, ge=0, le=8)

    @model_validator(mode="after")
    def validate_collection_and_limits(self) -> Settings:
        """Validate limits; the collection name is a version-agnostic alias.

        The collection name no longer binds a concrete embedding version: it
        points at the ``knowledgeos-bge-m3-current`` alias, which the operator
        re-points when upgrading to a new physical collection. The
        ``embedding_model_version`` still drives the retrieval payload filter.
        """
        if not self.qdrant_collection_name.startswith("knowledgeos-"):
            raise ValueError("QDRANT_COLLECTION_NAME must be a KnowledgeOS collection alias")
        if self.retrieval_default_top_k > self.retrieval_max_top_k:
            raise ValueError("RETRIEVAL_DEFAULT_TOP_K must not exceed RETRIEVAL_MAX_TOP_K")
        if self.evidence_min_score < self.clarification_min_score:
            raise ValueError("EVIDENCE_MIN_SCORE must not be below CLARIFICATION_MIN_SCORE")
        if self.prompt_version not in PROMPT_VERSIONS:
            raise ValueError(
                f"PROMPT_VERSION must be one of {sorted(PROMPT_VERSIONS)!r}, "
                f"got {self.prompt_version!r}"
            )
        if self.llm_provider not in SUPPORTED_LLM_PROVIDERS:
            raise ValueError(
                f"LLM_PROVIDER must be one of {sorted(SUPPORTED_LLM_PROVIDERS)!r}, "
                f"got {self.llm_provider!r}"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
