"""Centralized, validated application configuration using pydantic-settings."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.documind.core.constants import (
    DEFAULT_CSRF_HEADER_NAME,
    DEFAULT_SESSION_COOKIE_NAME,
    AppEnvironment,
    OCRProviderType,
    StorageProviderType,
    STTProviderType,
)

# Repository root (backend/documind/core/config.py -> parents[3])
BASE_DIR: Path = Path(__file__).resolve().parents[3]
BACKEND_DIR: Path = BASE_DIR / "backend"


class Settings(BaseSettings):
    """All runtime settings for DocuMind AI v2.

    Reads from process environment variables and optionally ``backend/.env``
    (or root ``.env``) during local development. Secret fields use ``SecretStr``
    so values are redacted in logs and ``repr()``.
    """

    model_config = SettingsConfigDict(
        env_file=(str(BACKEND_DIR / ".env"), str(BASE_DIR / ".env")),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Application & Logging
    # ------------------------------------------------------------------
    app_env: AppEnvironment = AppEnvironment.DEVELOPMENT
    app_name: str = "DocuMind AI"
    app_version: str = "2.0.0-dev"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    log_to_file: bool = False
    log_dir: Path = BASE_DIR / "logs"

    # ------------------------------------------------------------------
    # Origin, Proxy & Cookie Security (Option B: Single Origin)
    # ------------------------------------------------------------------
    public_base_url: str = "http://localhost:5173"
    extra_allowed_origins: list[str] = Field(default_factory=list)
    cookie_name: str = DEFAULT_SESSION_COOKIE_NAME
    csrf_header_name: str = DEFAULT_CSRF_HEADER_NAME
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cookie_domain: str | None = None
    session_ttl_hours: int = Field(default=168, ge=1, le=720)
    session_idle_timeout_minutes: int = Field(default=60, ge=1, le=10080)
    session_touch_interval_seconds: int = Field(default=60, ge=0, le=3600)
    login_rate_limit_attempts: int = Field(default=5, ge=1, le=100)
    login_rate_limit_window_seconds: int = Field(default=300, ge=10, le=3600)
    frontend_dist_dir: Path = BASE_DIR / "frontend" / "dist"

    # ------------------------------------------------------------------
    # Database (SQLite locally; Supabase Supavisor IPv4 Pooler in prod)
    # ------------------------------------------------------------------
    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'documind_v2_dev.db').as_posix()}"
    db_pool_size: int = Field(default=3, ge=1, le=20)
    db_max_overflow: int = Field(default=2, ge=0, le=20)
    db_prepare_threshold: int = Field(default=0, ge=0)
    db_echo: bool = False

    # ------------------------------------------------------------------
    # File Storage (Local dev/tests; Private Supabase Storage in prod)
    # ------------------------------------------------------------------
    storage_provider: StorageProviderType = StorageProviderType.LOCAL
    local_storage_dir: Path = BASE_DIR / "data" / "v2_uploads"
    supabase_url: str | None = None
    supabase_service_role_key: SecretStr | None = None
    supabase_storage_bucket: str = "documind-documents"
    global_storage_warning_mb: int = Field(default=800, ge=1)

    # ------------------------------------------------------------------
    # OpenAI Configuration (Primary LLM & Embedding Provider)
    # ------------------------------------------------------------------
    openai_api_key: SecretStr | None = None
    openai_chat_model: str = "gpt-4o-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = Field(default=1536, ge=64)
    openai_stt_model: str = "gpt-4o-mini-transcribe"
    openai_temperature: float = Field(default=0.3, ge=0.0, le=2.0)

    # ------------------------------------------------------------------
    # Approved Quotas & Processing Concurrency
    # ------------------------------------------------------------------
    max_threads_per_user: int = Field(default=3, ge=1, le=3)
    max_file_size_mb: int = Field(default=10, ge=1, le=100)
    max_docs_per_user: int = Field(default=10, ge=1, le=1000)
    max_total_storage_mb_per_user: int = Field(default=100, ge=1, le=10000)
    max_ocr_pages: int = Field(default=15, ge=0, le=500)
    ocr_truncate_on_limit: bool = True
    max_concurrent_processing_jobs_per_user: int = Field(default=2, ge=1, le=10)
    max_global_concurrent_processing_jobs: int = Field(default=1, ge=1, le=16)
    stale_processing_timeout_minutes: int = Field(default=10, ge=1, le=120)

    # ------------------------------------------------------------------
    # Context Window Management (Hard 2,000 Input + 600 Output Cap)
    # ------------------------------------------------------------------
    max_input_tokens: int = Field(default=2000, ge=256, le=32000)
    max_output_tokens: int = Field(default=600, ge=64, le=8192)
    system_prompt_token_budget: int = Field(default=200, ge=50)
    user_query_token_budget: int = Field(default=150, ge=32)
    retrieved_chunks_token_budget: int = Field(default=950, ge=100)
    rolling_summary_token_budget: int = Field(default=250, ge=0)
    recent_history_token_budget: int = Field(default=450, ge=0)
    max_chunk_reallocation_tokens: int = Field(default=300, ge=0)

    # ------------------------------------------------------------------
    # Chunking, Retrieval & Optional Evaluation
    # ------------------------------------------------------------------
    chunk_size_tokens: int = Field(default=400, ge=50, le=2000)
    chunk_overlap_tokens: int = Field(default=80, ge=0, le=500)
    top_k_results: int = Field(default=5, ge=1, le=20)
    min_similarity_score: float = Field(default=0.20, ge=0.0, le=1.0)
    enable_grounding_eval: bool = False

    # ------------------------------------------------------------------
    # Controlled LangGraph Checkpoint Retention & Summarization
    # ------------------------------------------------------------------
    checkpoint_retention_count: int = Field(default=5, ge=1, le=100)
    checkpoint_retention_preserve_incomplete: bool = True
    summary_trigger_min_new_messages: int = Field(default=6, ge=2, le=50)
    summary_keep_recent_messages: int = Field(default=4, ge=2, le=20)
    thread_execution_lock_timeout_seconds: int = Field(default=180, ge=30, le=900)
    sse_heartbeat_interval_seconds: int = Field(default=15, ge=1, le=60)

    # ------------------------------------------------------------------
    # OCR & Voice
    # ------------------------------------------------------------------
    enable_ocr: bool = True
    ocr_provider: OCRProviderType = OCRProviderType.TESSERACT
    ocr_languages: str = "eng+hin"
    ocr_dpi: int = Field(default=180, ge=72, le=300)
    ocr_min_text_chars_per_page: int = Field(default=30, ge=0, le=500)

    enable_voice: bool = True
    stt_provider: STTProviderType = STTProviderType.OPENAI
    stt_timeout_seconds: float = Field(default=30.0, ge=5.0, le=120.0)
    max_audio_size_mb: int = Field(default=10, ge=1, le=25)
    max_audio_duration_seconds: int = Field(default=120, ge=5, le=600)
    voice_rate_limit_attempts: int = Field(default=15, ge=1, le=120)
    voice_rate_limit_window_seconds: int = Field(default=60, ge=10, le=3600)

    @field_validator("public_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        return value.upper()

    @field_validator("cookie_domain")
    @classmethod
    def _empty_domain_to_none(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return value.strip()

    @computed_field
    @property
    def is_production(self) -> bool:
        return self.app_env == AppEnvironment.PRODUCTION

    @computed_field
    @property
    def database_is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @computed_field
    @property
    def database_is_postgres(self) -> bool:
        return self.database_url.startswith(("postgresql", "postgres://"))

    @computed_field
    @property
    def allowed_origins(self) -> list[str]:
        origins = [self.public_base_url]
        for origin in self.extra_allowed_origins:
            cleaned = origin.rstrip("/")
            if cleaned and cleaned not in origins:
                origins.append(cleaned)
        return origins

    @computed_field
    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @computed_field
    @property
    def max_total_storage_bytes_per_user(self) -> int:
        return self.max_total_storage_mb_per_user * 1024 * 1024

    @computed_field
    @property
    def max_audio_size_bytes(self) -> int:
        return self.max_audio_size_mb * 1024 * 1024

    @model_validator(mode="after")
    def _validate_invariants(self) -> "Settings":
        # 1. Token budgets must never exceed max_input_tokens
        budget_sum = (
            self.system_prompt_token_budget
            + self.user_query_token_budget
            + self.retrieved_chunks_token_budget
            + self.rolling_summary_token_budget
            + self.recent_history_token_budget
        )
        if budget_sum > self.max_input_tokens:
            raise ValueError(
                f"Sum of component token budgets ({budget_sum}) exceeds "
                f"max_input_tokens ({self.max_input_tokens})."
            )

        # 2. Chunk overlap must be strictly less than chunk size
        if self.chunk_overlap_tokens >= self.chunk_size_tokens:
            raise ValueError(
                f"chunk_overlap_tokens ({self.chunk_overlap_tokens}) must be less "
                f"than chunk_size_tokens ({self.chunk_size_tokens})."
            )

        # 3. Supabase storage requires URL and service-role key
        if self.storage_provider == StorageProviderType.SUPABASE and (
            not self.supabase_url or not self.supabase_service_role_key
        ):
            raise ValueError(
                "supabase_url and supabase_service_role_key are required when "
                "storage_provider='supabase'."
            )

        # 4. Strict production safety invariants (Render Free + Supabase Free rules)
        if self.app_env == AppEnvironment.PRODUCTION:
            if self.database_is_sqlite:
                raise ValueError(
                    "SQLite is forbidden in production. Configure a PostgreSQL "
                    "Supavisor pooler DATABASE_URL."
                )
            if self.storage_provider != StorageProviderType.SUPABASE:
                raise ValueError(
                    "Production must use private Supabase Storage "
                    "(storage_provider='supabase')."
                )
            if not self.cookie_secure:
                raise ValueError("cookie_secure must be True in production.")
            if not self.public_base_url.startswith("https://"):
                raise ValueError("public_base_url must use https:// in production.")
            if self.cookie_samesite == "none" and not self.cookie_secure:
                raise ValueError("SameSite=None requires cookie_secure=True.")

        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance (clear cache in tests if env changes)."""
    return Settings()
