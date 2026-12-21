"""Single-command local runner for DocuMind AI v2 (single-origin mode).

Serves the compiled React SPA and FastAPI backend together on http://localhost:8000
using local SQLite + local disk storage (zero Docker required).

Usage:
    .venv\\Scripts\\python.exe scripts/run_local.py
    .venv\\Scripts\\python.exe scripts/run_local.py --rebuild
    .venv\\Scripts\\python.exe scripts/run_local.py --port 8080 --no-reload
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_ENV = ROOT_DIR / "backend" / ".env"
ROOT_ENV = ROOT_DIR / ".env"
FRONTEND_DIR = ROOT_DIR / "frontend"
FRONTEND_DIST_INDEX = FRONTEND_DIR / "dist" / "index.html"
ALEMBIC_INI = ROOT_DIR / "backend" / "alembic.ini"


def _read_env_keys(path: Path) -> dict[str, str]:
    """Read key presence/values from a dotenv file without printing secrets."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _has_real_openai_key(env_map: dict[str, str]) -> bool:
    key = env_map.get("OPENAI_API_KEY", "").strip()
    if not key:
        return False
    lower = key.lower()
    return "your_openai" not in lower and "placeholder" not in lower and "example" not in lower


def _ensure_frontend_build(*, force_rebuild: bool) -> None:
    if FRONTEND_DIST_INDEX.is_file() and not force_rebuild:
        return
    npm_cmd = shutil.which("npm")
    if not npm_cmd:
        raise RuntimeError("npm not found on PATH; cannot build frontend/dist.")
    print("[DocuMind] Building React frontend (frontend/dist)...")
    subprocess.run([npm_cmd, "--prefix", str(FRONTEND_DIR), "run", "build"], check=True)


def _run_migrations(env: dict[str, str]) -> None:
    print("[DocuMind] Ensuring local database schema is up to date (Alembic upgrade head)...")
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        cwd=str(ROOT_DIR),
        env=env,
        check=True,
    )


def _build_runtime_env(*, host: str, port: int) -> tuple[dict[str, str], bool]:
    env = os.environ.copy()
    file_env: dict[str, str] = {}
    # Match Settings priority: backend/.env overrides root .env.
    file_env.update(_read_env_keys(ROOT_ENV))
    file_env.update(_read_env_keys(BACKEND_ENV))

    # Safe local defaults (never overwrite an explicit user setting).
    env.setdefault("APP_ENV", file_env.get("APP_ENV") or "development")
    env.setdefault("COOKIE_SECURE", file_env.get("COOKIE_SECURE") or "false")
    env.setdefault("STORAGE_PROVIDER", file_env.get("STORAGE_PROVIDER") or "local")

    # Ensure single-origin works smoothly for both localhost and 127.0.0.1.
    primary_url = f"http://{host}:{port}"
    alt_host = "127.0.0.1" if host == "localhost" else "localhost"
    alt_url = f"http://{alt_host}:{port}"
    if "PUBLIC_BASE_URL" not in env and "PUBLIC_BASE_URL" not in file_env:
        env["PUBLIC_BASE_URL"] = primary_url
    if "EXTRA_ALLOWED_ORIGINS" not in env and "EXTRA_ALLOWED_ORIGINS" not in file_env:
        env["EXTRA_ALLOWED_ORIGINS"] = json.dumps([alt_url])

    # Disable OCR cleanly only when user didn't choose and Tesseract binary is absent.
    if (
        "ENABLE_OCR" not in env
        and "ENABLE_OCR" not in file_env
        and shutil.which("tesseract") is None
    ):
        env["ENABLE_OCR"] = "false"

    combined = {**file_env, **env}
    return env, _has_real_openai_key(combined)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run DocuMind AI v2 locally with one command.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000).")
    parser.add_argument("--rebuild", action="store_true", help="Force React production rebuild.")
    parser.add_argument("--no-reload", action="store_true", help="Disable uvicorn auto-reload.")
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Validate setup and run migrations without starting the server.",
    )
    args = parser.parse_args(argv)

    env, has_key = _build_runtime_env(host=args.host, port=args.port)
    _ensure_frontend_build(force_rebuild=args.rebuild)
    _run_migrations(env)

    print()
    print("============================================================")
    print(f"  DocuMind AI v2 running at:  http://{args.host}:{args.port}")
    print(f"  API docs (dev):             http://{args.host}:{args.port}/api/docs")
    print(f"  Health check:               http://{args.host}:{args.port}/api/v1/health")
    if not has_key:
        print("  WARNING: OPENAI_API_KEY not set (or placeholder).")
        print("           Add it to backend/.env for live AI, embeddings & voice STT.")
    if env.get("ENABLE_OCR") == "false" and shutil.which("tesseract") is None:
        print("  NOTE: Tesseract not found locally -> OCR auto-disabled for this run.")
    print("  Press Ctrl+C to stop.")
    print("============================================================")
    print()

    if args.check_only:
        print("[DocuMind] Check-only mode complete.")
        return 0

    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "backend.documind.main:app",
        "--host",
        args.host,
        "--port",
        str(args.port),
    ]
    if not args.no_reload:
        cmd.append("--reload")

    return subprocess.run(cmd, cwd=str(ROOT_DIR), env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
