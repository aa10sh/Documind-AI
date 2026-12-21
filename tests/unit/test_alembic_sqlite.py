"""Tests for Alembic initial migration on SQLite and offline PostgreSQL DDL."""

from io import StringIO
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from backend.documind.core.config import BACKEND_DIR

EXPECTED_TABLES = {
    "users",
    "sessions",
    "chat_threads",
    "thread_document_filters",
    "messages",
    "thread_summaries",
    "documents",
    "document_chunks",
}


def _make_alembic_config(db_url: str, *, stdout: StringIO | None = None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), stdout=stdout)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_alembic_upgrade_and_downgrade_sqlite(tmp_path: Path):
    db_file = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _make_alembic_config(db_url)

    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    tables = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES.issubset(tables)
    engine.dispose()

    command.downgrade(cfg, "base")

    engine = create_engine(db_url)
    tables_after_down = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES.isdisjoint(tables_after_down)
    engine.dispose()

    command.upgrade(cfg, "head")
    engine = create_engine(db_url)
    assert EXPECTED_TABLES.issubset(set(inspect(engine).get_table_names()))
    engine.dispose()


def test_alembic_offline_postgresql_ddl_includes_pgvector_and_hnsw(capsys):
    cfg = _make_alembic_config("postgresql+psycopg://u:p@localhost:5432/documind")
    command.upgrade(cfg, "head", sql=True)

    sql_output = capsys.readouterr().out
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql_output
    assert "VECTOR(1536)" in sql_output
    assert "JSONB" in sql_output
    assert "USING hnsw (embedding vector_cosine_ops)" in sql_output
    assert "ck_chat_threads_slot_range" in sql_output
    assert "uq_chat_threads_user_slot" in sql_output
    assert "uq_documents_user_sha256" in sql_output
