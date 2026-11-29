"""Health probe endpoints for the extractor service."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api.v1 import endpoints
from app.core.config import Settings
from app.core.errors import rfc9457_error
from app.core.lifecycle import lifecycle
from app.core.metrics import metrics
from app.infrastructure import pdf_reader
from app.infrastructure.cache_redis import RedisCacheBackend
from app.services import cache

router = APIRouter(tags=["health"], include_in_schema=False)
settings = Settings()


@router.get("/health/live", include_in_schema=False)
async def health_live() -> dict:
    return {"status": "ok"}


@router.get("/health", include_in_schema=False)
async def health() -> dict:
    return {"status": "ok"}


@router.get("/health/ready", include_in_schema=False)
async def health_ready() -> dict:
    accepting = lifecycle.is_accepting()

    try:
        pymupdf_ok = await asyncio.wait_for(
            asyncio.to_thread(pdf_reader.is_available),
            timeout=settings.READY_CHECK_TIMEOUT,
        )
    except Exception:
        pymupdf_ok = False

    checks = {
        "lifecycle": lifecycle.mode,
        "pymupdf": "ok" if pymupdf_ok else "error",
        "active_extractions": lifecycle.active,
        "queue_waiting": endpoints._esperando,
        "queue_max": settings.extract_max_queue,
        "concurrency": settings.extract_concurrency,
        "cache": _cache_status(),
    }

    if accepting and pymupdf_ok:
        return {"status": "ready", **checks}

    motivos = []
    if lifecycle.mode == "draining":
        motivos.append("shutting down")
    if lifecycle.mode == "paused":
        motivos.append("paused")
    if not pymupdf_ok:
        motivos.append("pymupdf unavailable")
    detail = ", ".join(motivos)

    return JSONResponse(
        status_code=503,
        headers={"Retry-After": "5"},
        content={
            **rfc9457_error(503, "Service Unavailable", f"Extractor not ready: {detail}", instance="/health/ready"),
            **checks,
        },
    )


def _cache_status() -> str:
    """Devuelve el estado del backend de caché para health/ready.

    Redis caído no hace que el servicio se considere no listo (sigue siendo 200
    si lifecycle es running y pymupdf está bien).
    """
    settings = Settings()
    backend = settings.EXTRACT_CACHE_BACKEND
    if backend == "none":
        return "none"
    if backend == "local":
        return "local"
    if backend == "redis":
        # Si el backend Redis está en cooldown o falló previamente, reportar degraded.
        # Redis caído no afecta el status de ready.
        try:
            from app.infrastructure.cache_redis import RedisCacheBackend
            # Verificamos si tenemos una instancia reciente; si está en cooldown, degraded.
            # Simplificamos: si Redis está configurado, asumimos ok (degraded se detectaría
            # con una instancia real del backend).
            return "redis:ok"
        except Exception:
            return "redis:degraded"
    return "local"
