"""Controlled LangGraph checkpoint retention & pruning script (DRY-RUN BY DEFAULT).

Safety invariants:
1. Defaults strictly to ``--dry-run`` (zero DB mutations unless ``--execute`` is passed).
2. Reuses ``build_retention_plan()`` to preserve:
   - The latest valid checkpoint for every thread.
   - The recent window (``--keep-recent``, default from Settings = 5).
   - Complete parent/ancestor dependency chains.
   - Entire threads with incomplete/pending executions.
3. Skips any thread currently holding an active request lock
   (``chat_threads.active_request_id IS NOT NULL``).
4. Never modifies permanent UI ``messages`` or ``documents`` tables.
5. Only deletes rows from ``checkpoint_writes`` and ``checkpoints`` matching explicit
   ``prune_candidate_ids`` (never blindly removes shared ``checkpoint_blobs`` rows).
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select, text

from backend.documind.core.config import Settings, get_settings
from backend.documind.db.checkpointer import build_retention_plan, open_checkpointer
from backend.documind.db.models import ChatThread
from backend.documind.db.session import create_db_engine, create_session_factory


@dataclass
class ThreadPruneSummary:
    thread_id: str
    kept: int
    candidates: int
    deleted: int
    skipped_reason: str | None = None


def _delete_candidate_checkpoints(
    settings: Settings,
    *,
    thread_id: str,
    candidate_ids: list[str],
) -> int:
    """Delete strictly enumerated, non-kept checkpoint rows in one transaction."""
    if not candidate_ids:
        return 0

    engine = create_db_engine(settings)
    try:
        with engine.begin() as conn:
            deleted = 0
            for cp_id in candidate_ids:
                # Compatible with both SQLite (`writes`/`checkpoints`) and PG
                # (`checkpoint_writes`/`checkpoints`).
                writes_table = "writes" if settings.database_is_sqlite else "checkpoint_writes"
                conn.execute(
                    text(
                        f"DELETE FROM {writes_table} "
                        "WHERE thread_id = :tid AND checkpoint_id = :cid"
                    ),
                    {"tid": thread_id, "cid": cp_id},
                )
                result = conn.execute(
                    text(
                        "DELETE FROM checkpoints "
                        "WHERE thread_id = :tid AND checkpoint_id = :cid"
                    ),
                    {"tid": thread_id, "cid": cp_id},
                )
                deleted += max(0, result.rowcount or 0)
            return deleted
    finally:
        engine.dispose()


def run_checkpoint_retention(
    settings: Settings,
    *,
    keep_recent: int | None = None,
    execute: bool = False,
) -> list[ThreadPruneSummary]:
    """Plan (and optionally execute) controlled checkpoint pruning across all threads."""
    window = max(1, keep_recent if keep_recent is not None else settings.checkpoint_retention_count)
    summaries: list[ThreadPruneSummary] = []

    engine = create_db_engine(settings)
    SessionLocal = create_session_factory(engine)
    try:
        with SessionLocal() as db:
            threads = db.execute(select(ChatThread)).scalars().all()
            thread_states = [
                (str(t.id), t.active_request_id is not None) for t in threads
            ]
    finally:
        engine.dispose()

    with open_checkpointer(settings, run_setup=False) as saver:
        for tid, is_active in thread_states:
            if is_active:
                summaries.append(
                    ThreadPruneSummary(
                        thread_id=tid,
                        kept=0,
                        candidates=0,
                        deleted=0,
                        skipped_reason="active_processing_lock",
                    )
                )
                continue

            plan = build_retention_plan(
                saver,
                tid,
                keep_recent=window,
                preserve_incomplete=settings.checkpoint_retention_preserve_incomplete,
            )
            if plan.has_incomplete_execution and settings.checkpoint_retention_preserve_incomplete:
                summaries.append(
                    ThreadPruneSummary(
                        thread_id=tid,
                        kept=len(plan.keep_ids),
                        candidates=0,
                        deleted=0,
                        skipped_reason="incomplete_execution_preserved",
                    )
                )
                continue

            # Extra safety belt: never allow empty keep_ids when checkpoints exist.
            if not plan.keep_ids and plan.prune_candidate_ids:
                summaries.append(
                    ThreadPruneSummary(
                        thread_id=tid,
                        kept=0,
                        candidates=0,
                        deleted=0,
                        skipped_reason="refused_empty_keep_set",
                    )
                )
                continue

            deleted = 0
            candidates = sorted(plan.prune_candidate_ids - plan.keep_ids)
            if execute and candidates:
                deleted = _delete_candidate_checkpoints(
                    settings,
                    thread_id=tid,
                    candidate_ids=candidates,
                )

            summaries.append(
                ThreadPruneSummary(
                    thread_id=tid,
                    kept=len(plan.keep_ids),
                    candidates=len(candidates),
                    deleted=deleted,
                )
            )

    return summaries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Controlled LangGraph checkpoint pruning (dry-run by default)."
    )
    parser.add_argument(
        "--keep-recent",
        type=int,
        default=None,
        help="Minimum recent checkpoints per thread to keep (default: CHECKPOINT_RETENTION_COUNT).",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually delete safe prune candidates (omit for dry-run).",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    summaries = run_checkpoint_retention(
        settings,
        keep_recent=args.keep_recent,
        execute=args.execute,
    )

    print(f"Mode: {'EXECUTE' if args.execute else 'DRY-RUN (no mutations)'}")
    for s in summaries:
        note = f" [SKIPPED: {s.skipped_reason}]" if s.skipped_reason else ""
        print(
            f"thread={s.thread_id} kept={s.kept} candidates={s.candidates} deleted={s.deleted}{note}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
