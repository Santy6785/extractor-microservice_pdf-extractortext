"""Endpoints internos de diagnóstico y control (no expuestos por Traefik)."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.api.v1 import endpoints
from app.core.config import Settings
from app.core.errors import rfc9457_error
from app.core.lifecycle import LifecycleConflict, lifecycle, schedule_self_sigterm
from app.core.metrics import metrics
from app.core.trace import trace_buffer
from app.services import cache

settings = Settings()
router = APIRouter(prefix="/internal", include_in_schema=False)


def _require_token(request: Request) -> None:
    if settings.INTERNAL_TOKEN == "":
        raise HTTPException(
            status_code=404,
            detail=rfc9457_error(404, "Not Found", "Not found"),
        )
    provided = request.headers.get("x-internal-token", "")
    if not secrets.compare_digest(provided.encode(), settings.INTERNAL_TOKEN.encode()):
        raise HTTPException(
            status_code=401,
            detail=rfc9457_error(401, "Unauthorized", "Missing or invalid internal token"),
        )


@router.get("/trace", include_in_schema=False)
async def internal_trace(request: Request, limit: int = Query(50, ge=1, le=200)) -> dict:
    _require_token(request)
    return {"capacity": trace_buffer.capacity, "items": trace_buffer.list(limit)}


@router.get("/metrics", include_in_schema=False)
async def internal_metrics(request: Request) -> dict:
    _require_token(request)
    c = cache.default_cache
    snap = metrics.snapshot()
    cache_metrics = snap.pop("cache", {})
    return {
        "lifecycle": lifecycle.mode,
        "active_extractions": lifecycle.active,
        "queue_waiting": endpoints._esperando,
        "queue_max": settings.extract_max_queue,
        "concurrency": settings.extract_concurrency,
        "cache": {
            "hits": c.hits,
            "misses": c.misses,
            "size": len(c),
            "max_size": c.max_size,
            **cache_metrics,
        },
        **snap,
    }


@router.post("/lifecycle/pause", include_in_schema=False)
async def internal_lifecycle_pause(request: Request) -> dict:
    _require_token(request)
    try:
        lifecycle.pause()
    except LifecycleConflict:
        raise HTTPException(
            status_code=409,
            detail=rfc9457_error(409, "Conflict", "Cannot pause while draining"),
        )
    return {"lifecycle": lifecycle.mode}


@router.post("/lifecycle/resume", include_in_schema=False)
async def internal_lifecycle_resume(request: Request) -> dict:
    _require_token(request)
    try:
        lifecycle.resume()
    except LifecycleConflict:
        raise HTTPException(
            status_code=409,
            detail=rfc9457_error(409, "Conflict", "Cannot resume while draining"),
        )
    return {"lifecycle": lifecycle.mode}


@router.post("/lifecycle/shutdown", include_in_schema=False)
async def internal_lifecycle_shutdown(request: Request) -> dict:
    _require_token(request)
    lifecycle.start_draining()
    schedule_self_sigterm(0.5)
    return JSONResponse(status_code=202, content={"lifecycle": "draining"})
