"""Unit tests for DocuMind v2 core configuration invariants."""

import pytest
from pydantic import ValidationError

from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment, StorageProviderType


def _base_kwargs(**overrides):
    data = {
        "app_env": AppEnvironment.TEST,
        "_env_file": None,
        "public_base_url": "http://localhost:5173/",
        "database_url": "sqlite:///:memory:",
        "storage_provider": StorageProviderType.LOCAL,
    }
    data.update(overrides)
    return data


def test_default_approved_quotas_and_budgets():
    settings = Settings(**_base_kwargs())

    assert settings.max_threads_per_user == 3
    assert settings.max_file_size_mb == 10
    assert settings.max_docs_per_user == 10
    assert settings.max_total_storage_mb_per_user == 100
    assert settings.max_ocr_pages == 15
    assert settings.ocr_truncate_on_limit is True
    assert settings.max_concurrent_processing_jobs_per_user == 2
    assert settings.max_global_concurrent_processing_jobs == 1

    assert settings.max_input_tokens == 2000
    assert settings.max_output_tokens == 600
    budget_sum = (
        settings.system_prompt_token_budget
        + settings.user_query_token_budget
        + settings.retrieved_chunks_token_budget
        + settings.rolling_summary_token_budget
        + settings.recent_history_token_budget
    )
    assert budget_sum == 2000

    assert settings.public_base_url == "http://localhost:5173"
    assert settings.allowed_origins == ["http://localhost:5173"]
    assert settings.cookie_samesite == "lax"
    assert settings.cookie_domain is None
    assert settings.checkpoint_retention_count == 5
    assert settings.checkpoint_retention_preserve_incomplete is True


def test_token_budget_sum_cannot_exceed_max_input():
    with pytest.raises(ValidationError, match="exceeds max_input_tokens"):
        Settings(**_base_kwargs(retrieved_chunks_token_budget=1200))


def test_chunk_overlap_must_be_smaller_than_chunk_size():
    with pytest.raises(ValidationError, match="chunk_overlap_tokens"):
        Settings(**_base_kwargs(chunk_size_tokens=200, chunk_overlap_tokens=200))


def test_supabase_storage_requires_credentials():
    with pytest.raises(ValidationError, match="supabase_url"):
        Settings(**_base_kwargs(storage_provider=StorageProviderType.SUPABASE))


def test_production_forbids_sqlite_and_insecure_cookies():
    with pytest.raises(ValidationError, match="SQLite is forbidden in production"):
        Settings(
            **_base_kwargs(
                app_env=AppEnvironment.PRODUCTION,
                public_base_url="https://documind.onrender.com",
                cookie_secure=True,
                storage_provider=StorageProviderType.SUPABASE,
                supabase_url="https://example.supabase.co",
                supabase_service_role_key="dummy-key",
            )
        )

    with pytest.raises(ValidationError, match="cookie_secure must be True"):
        Settings(
            **_base_kwargs(
                app_env=AppEnvironment.PRODUCTION,
                public_base_url="https://documind.onrender.com",
                database_url="postgresql+psycopg://u:p@pooler.supabase.com:6543/postgres",
                cookie_secure=False,
                storage_provider=StorageProviderType.SUPABASE,
                supabase_url="https://example.supabase.co",
                supabase_service_role_key="dummy-key",
            )
        )

    with pytest.raises(ValidationError, match="private Supabase Storage"):
        Settings(
            **_base_kwargs(
                app_env=AppEnvironment.PRODUCTION,
                public_base_url="https://documind.onrender.com",
                database_url="postgresql+psycopg://u:p@pooler.supabase.com:6543/postgres",
                cookie_secure=True,
                storage_provider=StorageProviderType.LOCAL,
            )
        )


def test_production_valid_config_and_secret_redaction():
    settings = Settings(
        **_base_kwargs(
            app_env=AppEnvironment.PRODUCTION,
            public_base_url="https://documind.onrender.com/",
            database_url="postgresql+psycopg://u:p@pooler.supabase.com:6543/postgres",
            cookie_secure=True,
            storage_provider=StorageProviderType.SUPABASE,
            supabase_url="https://example.supabase.co",
            supabase_service_role_key="super-secret-role-key",
            openai_api_key="sk-super-secret",
        )
    )

    assert settings.is_production is True
    assert settings.database_is_postgres is True
    assert settings.allowed_origins == ["https://documind.onrender.com"]
    rendered = repr(settings)
    assert "super-secret-role-key" not in rendered
    assert "sk-super-secret" not in rendered
