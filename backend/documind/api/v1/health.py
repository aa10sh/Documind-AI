"""Shallow liveness and DB readiness health check routes."""

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.documind.api.deps import DbSessionDep, SettingsDep
from backend.documind.core.logging import logger
from backend.documind.db.base import utc_now

router = APIRouter(tags=["Health"])


@router.get("/health")
def liveness(settings: SettingsDep) -> dict:
    """Lightweight liveness check (avoids waking sleeping DB unnecessarily)."""
    return {
        "status": "healthy",
        "app_name": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env.value,
        "timestamp": utc_now().isoformat(),
    }


@router.get("/health/ready")
def readiness(
    db: DbSessionDep,
    settings: SettingsDep,
) -> JSONResponse:
    """Check database connectivity (and pgvector extension on PostgreSQL)."""
    try:
        db.execute(text("SELECT 1"))
        if settings.database_is_postgres:
            has_vector = db.execute(
                text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one_or_none()
            if not has_vector:
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={"status": "unhealthy", "reason": "pgvector extension missing"},
                )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ready", "timestamp": utc_now().isoformat()},
        )
    except SQLAlchemyError:
        logger.error("Readiness probe failed")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "unhealthy", "reason": "database unavailable"},
        )
