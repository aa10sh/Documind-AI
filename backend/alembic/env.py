"""Alembic migration environment integrated with DocuMind SQLAlchemy metadata."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, event, pool

from backend.documind.core.config import get_settings
from backend.documind.db import models  # noqa: F401  (registers ORM tables on metadata)
from backend.documind.db.base import Base
from backend.documind.db.session import _normalize_postgres_url

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_database_url() -> str:
    configured = (config.get_main_option("sqlalchemy.url") or "").strip()
    raw_url = configured if configured else get_settings().database_url
    return _normalize_postgres_url(raw_url)


def run_migrations_offline() -> None:
    """Run migrations without a live DB connection (generates SQL)."""
    url = _get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.startswith("sqlite"),
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live SQLite or PostgreSQL database."""
    url = _get_database_url()
    settings = get_settings()
    engine_kwargs: dict = {"poolclass": pool.NullPool, "future": True}

    if not url.startswith("sqlite") and settings.db_prepare_threshold == 0:
        # psycopg3 uses None (not 0) to disable prepared statements on Supavisor pooler.
        engine_kwargs["connect_args"] = {"prepare_threshold": None}

    connectable = create_engine(url, **engine_kwargs)

    if url.startswith("sqlite"):

        @event.listens_for(connectable, "connect")
        def _enable_fk(dbapi_connection, _record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=connection.dialect.name == "sqlite",
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
