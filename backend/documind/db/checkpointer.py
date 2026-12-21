"""LangGraph checkpointer factory and controlled checkpoint retention helpers.

Uses supported APIs from:
- ``langgraph-checkpoint-sqlite`` (local dev/tests)
- ``langgraph-checkpoint-postgres`` (Supabase PostgreSQL / Docker pgvector)

Note: Neither package exposes a built-in ``prune()`` method in 2.0.x, so:
- Full thread deletion/reset uses the supported ``checkpointer.delete_thread()``.
- Controlled retention planning walks ``checkpointer.list()`` and preserves:
  1. The latest valid checkpoint for the thread.
  2. The configurable recent checkpoint window (``checkpoint_retention_count``).
  3. All parent/dependency checkpoints needed to keep ancestor chains intact.
  4. Any checkpoints belonging to incomplete/pending executions.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.sqlite import SqliteSaver

from backend.documind.core.config import Settings, get_settings
from backend.documind.core.logging import logger


def _sqlite_path_from_url(database_url: str) -> str:
    if database_url.startswith("sqlite:///:memory:"):
        return ":memory:"
    if database_url.startswith("sqlite:///"):
        path = database_url[len("sqlite:///") :]
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        return path or ":memory:"
    return database_url


def _psycopg_conn_string(database_url: str) -> str:
    """Convert SQLAlchemy psycopg URL to plain libpq/psycopg URI for PostgresSaver."""
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url[len("postgresql+psycopg://") :]
    if database_url.startswith("postgres://"):
        return "postgresql://" + database_url[len("postgres://") :]
    return database_url


@contextmanager
def open_checkpointer(
    settings: Settings | None = None,
    *,
    run_setup: bool = False,
) -> Iterator[BaseCheckpointSaver]:
    """Open a LangGraph checkpointer matching the configured database backend."""
    cfg = settings or get_settings()

    if cfg.database_is_sqlite:
        conn_path = _sqlite_path_from_url(cfg.database_url)
        with SqliteSaver.from_conn_string(conn_path) as saver:
            if run_setup:
                saver.setup()
            yield saver
        return

    conn_str = _psycopg_conn_string(cfg.database_url)
    # Supavisor transaction pooler compatibility: psycopg3 uses None (NOT 0) to disable
    # prepared statements (0 prepares immediately on the first execution).
    with PostgresSaver.from_conn_string(conn_str) as saver:
        if cfg.db_prepare_threshold == 0 and hasattr(saver, "conn"):
            try:
                saver.conn.prepare_threshold = None
            except (AttributeError, TypeError):
                logger.warning("Could not set prepare_threshold=None on PostgresSaver connection")
        if run_setup:
            saver.setup()
        yield saver


def delete_thread_checkpoints(
    checkpointer: BaseCheckpointSaver,
    thread_id: str,
) -> None:
    """Purge all LangGraph checkpoints for a thread using the supported API."""
    checkpointer.delete_thread(str(thread_id))


@dataclass(frozen=True)
class CheckpointRetentionPlan:
    """Result of inspecting a thread's checkpoints under the retention policy."""

    thread_id: str
    keep_ids: frozenset[str]
    prune_candidate_ids: frozenset[str]
    has_incomplete_execution: bool


def _extract_checkpoint_id(checkpoint_tuple: Any) -> str | None:
    config = getattr(checkpoint_tuple, "config", None) or {}
    configurable = config.get("configurable") or {}
    cp_id = configurable.get("checkpoint_id")
    return str(cp_id) if cp_id else None


def _extract_parent_id(checkpoint_tuple: Any) -> str | None:
    parent_cfg = getattr(checkpoint_tuple, "parent_config", None) or {}
    configurable = parent_cfg.get("configurable") or {}
    parent_id = configurable.get("checkpoint_id")
    return str(parent_id) if parent_id else None


def _is_incomplete(checkpoint_tuple: Any) -> bool:
    """Treat checkpoints with pending writes or explicit incomplete metadata as active."""
    pending_writes = getattr(checkpoint_tuple, "pending_writes", None) or []
    if pending_writes:
        return True
    checkpoint = getattr(checkpoint_tuple, "checkpoint", None) or {}
    channel_values = checkpoint.get("channel_values") or {}
    if channel_values.get("status") in {"pending", "processing", "running"}:
        return True
    metadata = getattr(checkpoint_tuple, "metadata", None) or {}
    return bool(metadata.get("incomplete"))


def build_retention_plan(
    checkpointer: BaseCheckpointSaver,
    thread_id: str,
    *,
    keep_recent: int = 5,
    preserve_incomplete: bool = True,
) -> CheckpointRetentionPlan:
    """Compute which checkpoint IDs must be kept vs. are safe prune candidates.

    Never mutates storage directly — prioritizes recovery correctness and lets
    dry-run scripts review candidates before any cleanup occurs.
    """
    config = {"configurable": {"thread_id": str(thread_id)}}
    tuples = list(checkpointer.list(config))
    if not tuples:
        return CheckpointRetentionPlan(
            thread_id=str(thread_id),
            keep_ids=frozenset(),
            prune_candidate_ids=frozenset(),
            has_incomplete_execution=False,
        )

    all_ids: list[str] = []
    parent_map: dict[str, str | None] = {}
    has_incomplete = False
    incomplete_seeds: list[str] = []

    for item in tuples:
        cp_id = _extract_checkpoint_id(item)
        if not cp_id:
            continue
        all_ids.append(cp_id)
        parent_map[cp_id] = _extract_parent_id(item)
        if _is_incomplete(item):
            has_incomplete = True
            incomplete_seeds.append(cp_id)

    # Always preserve the entire thread if any incomplete execution exists and guard is enabled.
    if preserve_incomplete and has_incomplete:
        return CheckpointRetentionPlan(
            thread_id=str(thread_id),
            keep_ids=frozenset(all_ids),
            prune_candidate_ids=frozenset(),
            has_incomplete_execution=True,
        )

    # Checkpoints are returned newest-first by LangGraph; keep latest + recent window.
    window_size = max(1, keep_recent)
    seeds = list(all_ids[:window_size]) + incomplete_seeds

    keep: set[str] = set()
    # Walk parent chain from every seeded checkpoint so ancestor references never break.
    for seed in seeds:
        current: str | None = seed
        while current and current not in keep:
            keep.add(current)
            current = parent_map.get(current)

    prune_candidates = frozenset(cp_id for cp_id in all_ids if cp_id not in keep)
    return CheckpointRetentionPlan(
        thread_id=str(thread_id),
        keep_ids=frozenset(keep),
        prune_candidate_ids=prune_candidates,
        has_incomplete_execution=has_incomplete,
    )
