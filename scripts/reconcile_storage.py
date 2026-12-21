"""Safe storage reconciliation script (DRY-RUN BY DEFAULT).

Checks consistency between PostgreSQL/SQLite ``documents`` rows and the configured
``FileStorageProvider`` (private Supabase Storage or local dev storage):

1. ``DELETED`` tombstones whose backing file still exists in storage (safe cleanup candidates).
2. Active/non-deleted documents whose backing file is missing (reported for operator review).
3. On local storage only: orphaned files on disk not referenced by any DB row (report only).

Never deletes active documents, historical chat messages, or citation references.
Pass ``--execute`` explicitly to delete backing blobs for ``DELETED`` tombstones only.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select

from backend.documind.core.config import Settings, get_settings
from backend.documind.core.constants import DocumentStatus, StorageProviderType
from backend.documind.db.models import Document
from backend.documind.db.session import create_db_engine, create_session_factory
from backend.documind.storage import LocalFileStorage, SupabaseStorage
from backend.documind.storage.base import FileStorageProvider


@dataclass
class ReconcileReport:
    tombstone_blobs_found: list[str] = field(default_factory=list)
    tombstone_blobs_deleted: list[str] = field(default_factory=list)
    missing_active_blobs: list[str] = field(default_factory=list)
    local_orphan_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _build_storage(settings: Settings) -> FileStorageProvider:
    if settings.storage_provider == StorageProviderType.SUPABASE:
        if not settings.supabase_url or not settings.supabase_service_role_key:
            raise ValueError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required.")
        return SupabaseStorage(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key.get_secret_value(),
            bucket=settings.supabase_storage_bucket,
        )
    return LocalFileStorage(settings.local_storage_dir)


def reconcile_storage(
    settings: Settings,
    *,
    storage: FileStorageProvider | None = None,
    execute: bool = False,
) -> ReconcileReport:
    """Inspect (and optionally clean up ``DELETED`` tombstones only)."""
    store = storage or _build_storage(settings)
    report = ReconcileReport()
    engine = create_db_engine(settings)
    SessionLocal = create_session_factory(engine)

    try:
        with SessionLocal() as db:
            docs = db.execute(select(Document)).scalars().all()
            known_keys = {d.storage_key for d in docs}

            for doc in docs:
                key = doc.storage_key
                try:
                    exists = store.exists(storage_key=key)
                except Exception as exc:  # noqa: BLE001
                    report.errors.append(f"exists check failed for {doc.id}: {exc}")
                    continue

                if doc.status == DocumentStatus.DELETED.value:
                    if exists:
                        report.tombstone_blobs_found.append(key)
                        if execute:
                            try:
                                store.delete(storage_key=key)
                                report.tombstone_blobs_deleted.append(key)
                            except Exception as exc:  # noqa: BLE001
                                report.errors.append(f"delete failed for {doc.id}: {exc}")
                elif not exists:
                    report.missing_active_blobs.append(f"{doc.id}:{key}")

        # Report-only local orphan scan (never auto-deleted)
        if isinstance(store, LocalFileStorage) and store.base_dir.is_dir():
            for path in store.base_dir.rglob("*"):
                if path.is_file():
                    rel = path.relative_to(store.base_dir).as_posix()
                    if rel not in known_keys:
                        report.local_orphan_files.append(rel)
    finally:
        engine.dispose()

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile document DB metadata with storage (dry-run by default)."
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Delete storage blobs belonging strictly to DELETED tombstones.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    report = reconcile_storage(settings, execute=args.execute)

    print(f"Mode: {'EXECUTE' if args.execute else 'DRY-RUN (no mutations)'}")
    print(f"DELETED tombstones with lingering blob: {len(report.tombstone_blobs_found)}")
    print(f"DELETED tombstone blobs removed:        {len(report.tombstone_blobs_deleted)}")
    print(f"Active docs missing storage blob:       {len(report.missing_active_blobs)}")
    print(f"Local orphan files (report-only):       {len(report.local_orphan_files)}")
    print(f"Errors:                                 {len(report.errors)}")

    for item in report.missing_active_blobs:
        print(f"  [MISSING ACTIVE] {item}")
    for item in report.local_orphan_files:
        print(f"  [LOCAL ORPHAN]   {item}")
    for err in report.errors:
        print(f"  [ERROR]          {err}", file=sys.stderr)

    return 1 if report.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
