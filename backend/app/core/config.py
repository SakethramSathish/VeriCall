"""Application configuration validated at startup via Pydantic Settings."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for API, dispatcher, and verification workers."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    vericall_env: Literal["development", "test", "staging", "production"] = "development"
    vericall_engine_version: str = "1.0.0"
    vericall_log_level: str = "INFO"
    vericall_default_workspace_id: str = "ws_demo"

    # Security & Auth
    vericall_jwt_secret: str = "change-me-local-dev-jwt-secret-min-32-chars"
    vericall_jwt_algorithm: str = "HS256"
    vericall_jwt_expire_minutes: int = 120
    vericall_demo_api_key: str = "vc_demo_ingest_key_local_only"
    vericall_allow_unauthenticated_demo: bool = True

    # PostgreSQL (source of truth)
    database_url: str = "postgresql+psycopg://vericall:vericall_dev_pw@localhost:5432/vericall"

    # Redis (message delivery & buffering)
    redis_url: str = "redis://localhost:6379/0"
    vericall_use_fakeredis: bool = False
    vericall_stream_key: str = "vericall:events:stream"
    vericall_dlq_stream_key: str = "vericall:events:dlq"
    vericall_consumer_group: str = "vericall-workers"

    # Worker & Ordering
    vericall_reorder_grace_seconds: float = Field(default=2.0, ge=0.0, le=300.0)
    vericall_max_reorder_buffer: int = Field(default=100, ge=1, le=10000)
    vericall_worker_concurrency: int = Field(default=8, ge=1, le=128)
    vericall_worker_batch_size: int = Field(default=32, ge=1, le=500)
    vericall_dispatcher_batch_size: int = Field(default=100, ge=1, le=1000)
    vericall_dispatcher_poll_seconds: float = Field(default=0.1, ge=0.01, le=10.0)
    vericall_max_retry_attempts: int = Field(default=5, ge=1, le=20)
    vericall_max_payload_bytes: int = Field(default=65536, ge=1024, le=1048576)
    vericall_max_batch_events: int = Field(default=2000, ge=1, le=10000)
    vericall_max_upload_bytes: int = Field(default=20 * 1024 * 1024, ge=1024)

    # Optional AI Semantic Evaluator
    vericall_llm_provider: Literal["disabled", "openai_compatible", "gemini", "mock"] = "disabled"
    vericall_llm_model: str = "gemini-2.5-flash"
    vericall_llm_api_key: str = ""
    vericall_llm_base_url: str = ""
    vericall_llm_timeout_seconds: float = Field(default=10.0, ge=0.5, le=120.0)
    vericall_llm_temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    vericall_llm_prompt_version: str = "sem-prompt-v1.0"

    @field_validator("vericall_jwt_secret")
    @classmethod
    def validate_secret_length(cls, v: str) -> str:
        if len(v) < 16:
            raise ValueError("VERICALL_JWT_SECRET must be at least 16 characters")
        return v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
