"""Export a single user's workspace data to JSON (read-only, zero secrets).

Exports:
- User profile metadata (explicitly excludes ``password_hash``)
- Document metadata (excludes raw storage credentials; preserves deletion status)
- Persistent chat threads and document filters
- Full retained conversation messages and citations

Usage:
    .venv\\Scripts\\python.exe scripts/export_user_data.py --email user@example.com --output export.json
    .venv\\Scripts\\python.exe scripts/export_user_data.py --email user@example.com --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select

from backend.documind.core.config import Settings, get_settings
from backend.documind.db.base import utc_now
from backend.documind.db.models import (
    ChatThread,
    Document,
    Message,
    ThreadDocumentFilter,
    User,
)
from backend.documind.db.session import create_db_engine, create_session_factory


def export_user_workspace(settings: Settings, *, email: str) -> dict:
    """Read-only export of one user's records (no passwords, tokens, or other users)."""
    engine = create_db_engine(settings)
    SessionLocal = create_session_factory(engine)
    try:
        with SessionLocal() as db:
            user = db.execute(
                select(User).where(User.email == email.strip().lower())
            ).scalar_one_or_none()
            if user is None:
                raise LookupError(f"User not found: {email}")

            docs = db.execute(
                select(Document)
                .where(Document.user_id == user.id)
                .order_by(Document.created_at.asc())
            ).scalars().all()

            threads = db.execute(
                select(ChatThread)
                .where(ChatThread.user_id == user.id)
                .order_by(ChatThread.slot_number.asc())
            ).scalars().all()

            exported_threads = []
            for thread in threads:
                filter_ids = db.execute(
                    select(ThreadDocumentFilter.document_id).where(
                        ThreadDocumentFilter.thread_id == thread.id
                    )
                ).scalars().all()
                messages = db.execute(
                    select(Message)
                    .where(Message.thread_id == thread.id)
                    .order_by(Message.created_at.asc())
                ).scalars().all()
                exported_threads.append(
                    {
                        "id": str(thread.id),
                        "slot_number": thread.slot_number,
                        "title": thread.title,
                        "language_mode": thread.language_mode,
                        "document_filter_ids": [str(fid) for fid in filter_ids],
                        "created_at": thread.created_at.isoformat(),
                        "messages": [
                            {
                                "id": str(m.id),
                                "role": m.role,
                                "content": m.content,
                                "status": m.status,
                                "original_language": m.original_language,
                                "input_type": m.input_type,
                                "citations": m.citations or [],
                                "created_at": m.created_at.isoformat(),
                            }
                            for m in messages
                        ],
                    }
                )

            return {
                "exported_at": utc_now().isoformat(),
                "schema_version": "documind-v2",
                "user": {
                    "id": str(user.id),
                    "email": user.email,
                    "full_name": user.full_name,
                    "preferred_language": user.preferred_language,
                    "created_at": user.created_at.isoformat(),
                },
                "documents": [
                    {
                        "id": str(d.id),
                        "original_filename": d.original_filename,
                        "content_type": d.content_type,
                        "file_size_bytes": d.file_size_bytes,
                        "sha256_hash": d.sha256_hash,
                        "status": d.status,
                        "page_count": d.page_count,
                        "chunk_count": d.chunk_count,
                        "ocr_pages_processed": d.ocr_pages_processed,
                        "ocr_pages_skipped": d.ocr_pages_skipped,
                        "ocr_truncated": d.ocr_truncated,
                        "summary_cache": d.summary_cache,
                        "created_at": d.created_at.isoformat(),
                    }
                    for d in docs
                ],
                "threads": exported_threads,
            }
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only single-user workspace JSON export.")
    parser.add_argument("--email", required=True, help="Target user email address.")
    parser.add_argument("--output", help="Output JSON path (omit with --dry-run).")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate lookup and print summary counts without writing a file.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    try:
        payload = export_user_workspace(settings, email=args.email)
    except LookupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    msg_count = sum(len(t["messages"]) for t in payload["threads"])
    print(
        f"Prepared export: docs={len(payload['documents'])}, "
        f"threads={len(payload['threads'])}, messages={msg_count}"
    )

    if args.dry_run or not args.output:
        print("Dry-run mode: no file written. Pass --output <path> to save JSON.")
        return 0

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Export written to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
