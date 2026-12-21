"""Structured Loguru logging with request/user/thread correlation context."""

import sys
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from loguru import logger

# Correlation fields set per-request by middleware / auth dependencies
request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
user_id_ctx: ContextVar[str] = ContextVar("user_id", default="-")
thread_id_ctx: ContextVar[str] = ContextVar("thread_id", default="-")


def _inject_context(record: dict[str, Any]) -> None:
    """Attach correlation IDs to every log record without failing if unset."""
    record["extra"].setdefault("request_id", request_id_ctx.get())
    record["extra"].setdefault("user_id", user_id_ctx.get())
    record["extra"].setdefault("thread_id", thread_id_ctx.get())


def configure_logging(
    log_level: str = "INFO",
    log_to_file: bool = False,
    log_dir: Path | None = None,
) -> None:
    """Configure stdout-first structured logging suitable for Render and local dev."""
    logger.remove()
    logger.configure(patcher=_inject_context)

    console_format = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level: <8}</level> | "
        "req={extra[request_id]} user={extra[user_id]} thread={extra[thread_id]} | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
        "<level>{message}</level>"
    )

    logger.add(
        sys.stdout,
        format=console_format,
        level=log_level.upper(),
        enqueue=False,
        backtrace=False,
        diagnose=False,
    )

    if log_to_file and log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        logger.add(
            log_dir / "documind_v2.log",
            format=(
                "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | "
                "req={extra[request_id]} user={extra[user_id]} thread={extra[thread_id]} | "
                "{name}:{function}:{line} - {message}"
            ),
            rotation="10 MB",
            retention="10 days",
            compression="zip",
            level=log_level.upper(),
            backtrace=False,
            diagnose=False,
        )


__all__ = [
    "configure_logging",
    "logger",
    "request_id_ctx",
    "thread_id_ctx",
    "user_id_ctx",
]
