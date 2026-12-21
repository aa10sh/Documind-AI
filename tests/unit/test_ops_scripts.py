"""Unit tests for Module 10 dry-run backup, export, storage reconcile & checkpoint pruning scripts."""

import sys
from pathlib import Path

from backend.documind.core.config import Settings
from backend.documind.core.constants import AppEnvironment, DocumentStatus
from backend.documind.db.base import Base
from backend.documind.db.checkpointer import open_checkpointer
from backend.documind.db.models import Document
from backend.documind.db.repositories import AuthRepository, ConversationRepository
from backend.documind.db.session import create_db_engine, create_session_factory
from backend.documind.storage import LocalFileStorage

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.export_user_data import export_user_workspace
from scripts.prune_checkpoints import run_checkpoint_retention
from scripts.reconcile_storage import reconcile_storage


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env=AppEnvironment.TEST,
        _env_file=None,
        database_url=f"sqlite:///{(tmp_path / 'ops.db').as_posix()}",
        local_storage_dir=tmp_path / "uploads",
        checkpoint_retention_count=2,
        checkpoint_retention_preserve_incomplete=True,
    )


def test_reconcile_storage_dry_run_then_tombstone_only_cleanup(tmp_path: Path):
    settings = _make_settings(tmp_path)
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)
    storage = LocalFileStorage(settings.local_storage_dir)

    try:
        with SessionLocal() as db:
            user = AuthRepository(db).create_user(email="ops@example.com", password_hash="secret")
            active_doc = Document(
                user_id=user.id,
                original_filename="active.txt",
                storage_key="u/active.txt",
                content_type="text/plain",
                file_size_bytes=5,
                sha256_hash="a" * 64,
                status=DocumentStatus.COMPLETED.value,
            )
            deleted_doc = Document(
                user_id=user.id,
                original_filename="gone.txt",
                storage_key="u/gone.txt",
                content_type="text/plain",
                file_size_bytes=5,
                sha256_hash="b" * 64,
                status=DocumentStatus.DELETED.value,
            )
            missing_doc = Document(
                user_id=user.id,
                original_filename="missing.txt",
                storage_key="u/missing.txt",
                content_type="text/plain",
                file_size_bytes=5,
                sha256_hash="c" * 64,
                status=DocumentStatus.COMPLETED.value,
            )
            db.add_all([active_doc, deleted_doc, missing_doc])
            db.commit()

        storage.upload(storage_key="u/active.txt", data=b"hello", content_type="text/plain")
        storage.upload(storage_key="u/gone.txt", data=b"bye!!", content_type="text/plain")
        storage.upload(storage_key="u/orphan.txt", data=b"ghost", content_type="text/plain")

        # Dry-run must NOT delete anything.
        dry = reconcile_storage(settings, storage=storage, execute=False)
        assert dry.tombstone_blobs_found == ["u/gone.txt"]
        assert dry.tombstone_blobs_deleted == []
        assert len(dry.missing_active_blobs) == 1
        assert dry.local_orphan_files == ["u/orphan.txt"]
        assert storage.exists(storage_key="u/gone.txt") is True
        assert storage.exists(storage_key="u/active.txt") is True
        assert storage.exists(storage_key="u/orphan.txt") is True

        # Execute removes ONLY the DELETED tombstone blob; active & orphan stay untouched.
        live = reconcile_storage(settings, storage=storage, execute=True)
        assert live.tombstone_blobs_deleted == ["u/gone.txt"]
        assert storage.exists(storage_key="u/gone.txt") is False
        assert storage.exists(storage_key="u/active.txt") is True
        assert storage.exists(storage_key="u/orphan.txt") is True
    finally:
        engine.dispose()


def test_export_user_workspace_excludes_password_hash_and_other_users(tmp_path: Path):
    settings = _make_settings(tmp_path)
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)
    try:
        with SessionLocal() as db:
            auth_repo = AuthRepository(db)
            conv_repo = ConversationRepository(db)
            alice = auth_repo.create_user(email="alice@example.com", password_hash="argon2-secret")
            bob = auth_repo.create_user(email="bob@example.com", password_hash="bob-secret")
            t_alice = conv_repo.create_thread(user_id=alice.id, slot_number=1, title="Alice")
            t_bob = conv_repo.create_thread(user_id=bob.id, slot_number=1, title="Bob")
            conv_repo.add_message(
                thread_id=t_alice.id,
                user_id=alice.id,
                role="user",
                content="Hello Alice",
                content_en="Hello Alice",
            )
            conv_repo.add_message(
                thread_id=t_bob.id,
                user_id=bob.id,
                role="user",
                content="Hello Bob",
                content_en="Hello Bob",
            )
            db.commit()

        payload = export_user_workspace(settings, email="alice@example.com")
        assert payload["user"]["email"] == "alice@example.com"
        assert "password_hash" not in payload["user"]
        assert len(payload["threads"]) == 1
        assert payload["threads"][0]["title"] == "Alice"
        assert payload["threads"][0]["messages"][0]["content"] == "Hello Alice"
    finally:
        engine.dispose()


def test_prune_checkpoints_skips_active_thread_and_preserves_ancestors(tmp_path: Path):
    settings = _make_settings(tmp_path)
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    SessionLocal = create_session_factory(engine)

    try:
        with SessionLocal() as db:
            user = AuthRepository(db).create_user(email="cp@example.com", password_hash="h")
            conv = ConversationRepository(db)
            idle_thread = conv.create_thread(user_id=user.id, slot_number=1, title="Idle")
            busy_thread = conv.create_thread(user_id=user.id, slot_number=2, title="Busy")
            busy_thread.active_request_id = "req-in-flight"
            db.commit()
            idle_id = str(idle_thread.id)
            busy_id = str(busy_thread.id)

        with open_checkpointer(settings, run_setup=True) as saver:
            # Independent root checkpoint (no parent chain from latest) -> pruneable after window
            saver.put(
                {"configurable": {"thread_id": idle_id, "checkpoint_ns": ""}},
                {
                    "v": 1,
                    "id": "cp-0-old",
                    "ts": "2026-01-01T00:00:00+00:00",
                    "channel_values": {"step": 0},
                    "channel_versions": {},
                    "versions_seen": {},
                },
                {"source": "input", "step": 0, "writes": {}},
                {},
            )
            # 3 newer checkpoints forming a chain
            cfg = {"configurable": {"thread_id": idle_id, "checkpoint_ns": ""}}
            for idx in (1, 2, 3):
                cfg = saver.put(
                    cfg,
                    {
                        "v": 1,
                        "id": f"cp-chain-{idx}",
                        "ts": f"2026-01-01T00:0{idx}:00+00:00",
                        "channel_values": {"step": idx},
                        "channel_versions": {},
                        "versions_seen": {},
                    },
                    {"source": "loop", "step": idx, "writes": {}},
                    {},
                )
            # Busy thread has a checkpoint that must NEVER be pruned
            saver.put(
                {"configurable": {"thread_id": busy_id, "checkpoint_ns": ""}},
                {
                    "v": 1,
                    "id": "cp-busy-1",
                    "ts": "2026-01-01T00:00:00+00:00",
                    "channel_values": {"step": 1},
                    "channel_versions": {},
                    "versions_seen": {},
                },
                {"source": "input", "step": 1, "writes": {}},
                {},
            )

        dry = {
            s.thread_id: s
            for s in run_checkpoint_retention(settings, keep_recent=2, execute=False)
        }
        assert dry[busy_id].skipped_reason == "active_processing_lock"
        assert dry[idle_id].candidates == 1
        assert dry[idle_id].deleted == 0
        # Parent cp-chain-1 MUST remain protected as ancestor of cp-chain-2 & cp-chain-3
        assert dry[idle_id].kept == 3

        live = {
            s.thread_id: s
            for s in run_checkpoint_retention(settings, keep_recent=2, execute=True)
        }
        assert live[idle_id].deleted == 1
        assert live[busy_id].skipped_reason == "active_processing_lock"
        with open_checkpointer(settings, run_setup=False) as saver:
            remaining_idle = {
                t.config["configurable"]["checkpoint_id"]
                for t in saver.list({"configurable": {"thread_id": idle_id}})
            }
            assert remaining_idle == {"cp-chain-1", "cp-chain-2", "cp-chain-3"}
            remaining_busy = {
                t.config["configurable"]["checkpoint_id"]
                for t in saver.list({"configurable": {"thread_id": busy_id}})
            }
            assert remaining_busy == {"cp-busy-1"}
    finally:
        engine.dispose()
