"""SQLAlchemy engine, Supabase Supavisor pooler config, and session lifecycle."""

from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from backend.documind.core.config import Settings, get_settings


def _normalize_postgres_url(url: str) -> str:
    """Ensure SQLAlchemy uses the installed psycopg v3 driver for PostgreSQL URLs."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def _ensure_sqlite_parent_dir(url: str) -> None:
    """Create parent directory for file-based SQLite databases automatically."""
    if not url.startswith("sqlite:///") or url.startswith("sqlite:///:memory:"):
        return
    raw_path = url[len("sqlite:///") :]
    if raw_path:
        Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(settings: Settings | None = None) -> Engine:
    """Build a configured SQLAlchemy Engine for SQLite or PostgreSQL (Supavisor)."""
    cfg = settings or get_settings()
    url = _normalize_postgres_url(cfg.database_url)
    kwargs: dict[str, Any] = {
        "echo": cfg.db_echo,
        "pool_pre_ping": True,
        "future": True,
    }

    if url.startswith("sqlite"):
        _ensure_sqlite_parent_dir(url)
        kwargs["connect_args"] = {"check_same_thread": False}
        engine = create_engine(url, **kwargs)

        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine

    # PostgreSQL (Supabase Supavisor IPv4 pooler safe settings)
    kwargs["pool_size"] = cfg.db_pool_size
    kwargs["max_overflow"] = cfg.db_max_overflow
    if cfg.db_prepare_threshold == 0:
        # In psycopg3, prepare_threshold=0 prepares on the FIRST call, while
        # prepare_threshold=None completely disables prepared statements (required
        # for Supabase Supavisor transaction pooling on port 6543).
        kwargs["connect_args"] = {"prepare_threshold": None}
    return create_engine(url, **kwargs)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory where services control transaction commit/rollback."""
    return sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_db_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = create_session_factory(get_engine())
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a DB session (rolls back on unhandled errors).

    Services remain responsible for explicit commit boundaries.
    """
    session = get_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def dispose_engine() -> None:
    """Dispose cached engine/pool cleanly during shutdown or tests."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
