"""Aggregates all API v1 routers."""

from fastapi import APIRouter

from backend.documind.api.v1 import (
    auth,
    documents,
    health,
    messages,
    threads,
    voice,
    workspace,
)

api_v1_router = APIRouter()
api_v1_router.include_router(health.router)
api_v1_router.include_router(auth.router)
api_v1_router.include_router(documents.router)
api_v1_router.include_router(threads.router)
api_v1_router.include_router(messages.router)
api_v1_router.include_router(voice.router)
api_v1_router.include_router(workspace.router)
