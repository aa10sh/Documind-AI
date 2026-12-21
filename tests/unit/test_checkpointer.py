"""Unit tests for LangGraph checkpointer factory and controlled retention planner."""

from types import SimpleNamespace

from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment
from backend.documind.db.checkpointer import (
    build_retention_plan,
    delete_thread_checkpoints,
    open_checkpointer,
)


def test_sqlite_checkpointer_roundtrip_and_thread_delete(tmp_path):
    db_file = tmp_path / "checkpoints.db"
    settings = Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        database_url=f"sqlite:///{db_file.as_posix()}",
    )

    with open_checkpointer(settings, run_setup=True) as saver:
        cfg = {"configurable": {"thread_id": "thread-1", "checkpoint_ns": ""}}
        checkpoint = {
            "v": 1,
            "id": "cp-1",
            "ts": "2026-12-21T12:00:00+00:00",
            "channel_values": {"status": "completed"},
            "channel_versions": {},
            "versions_seen": {},
            "pending_sends": [],
        }
        saver.put(cfg, checkpoint, {"source": "loop", "step": 1, "writes": {}}, {})

        loaded = saver.get_tuple(cfg)
        assert loaded is not None
        assert loaded.checkpoint["id"] == "cp-1"

        plan = build_retention_plan(saver, "thread-1", keep_recent=5)
        assert "cp-1" in plan.keep_ids
        assert plan.prune_candidate_ids == frozenset()

        delete_thread_checkpoints(saver, "thread-1")
        assert saver.get_tuple(cfg) is None


class _FakeCheckpointer:
    def __init__(self, items):
        self._items = items

    def list(self, _config):
        return self._items


def _cp(cp_id: str, parent_id: str | None = None, *, pending=None, status="completed"):
    return SimpleNamespace(
        config={"configurable": {"checkpoint_id": cp_id}},
        parent_config={"configurable": {"checkpoint_id": parent_id}} if parent_id else None,
        pending_writes=pending or [],
        checkpoint={"channel_values": {"status": status}},
        metadata={},
    )


def test_retention_plan_preserves_parent_chain_and_incomplete_executions():
    # Newest-first: cp-new -> cp-mid -> cp-root; orphan old branch cp-old-branch
    fake = _FakeCheckpointer(
        [
            _cp("cp-new", "cp-mid"),
            _cp("cp-mid", "cp-root"),
            _cp("cp-old-branch", None),
            _cp("cp-root", None),
        ]
    )
    plan = build_retention_plan(fake, "t1", keep_recent=1, preserve_incomplete=True)
    assert plan.keep_ids == {"cp-new", "cp-mid", "cp-root"}
    assert plan.prune_candidate_ids == {"cp-old-branch"}
    assert plan.has_incomplete_execution is False

    # Incomplete execution blocks all pruning
    incomplete_fake = _FakeCheckpointer(
        [
            _cp("cp-active", "cp-root", pending=[("node", "write", 1)]),
            _cp("cp-old-branch", None),
            _cp("cp-root", None),
        ]
    )
    guarded = build_retention_plan(
        incomplete_fake, "t1", keep_recent=1, preserve_incomplete=True
    )
    assert guarded.has_incomplete_execution is True
    assert guarded.prune_candidate_ids == frozenset()
    assert guarded.keep_ids == {"cp-active", "cp-old-branch", "cp-root"}
