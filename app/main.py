"""FastAPI application entry point for the PDF text extraction microservice."""

from contextlib import asynccontextmanager
from typing import AsyncGenerator

import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from starlette.responses import JSONResponse

from app.api.v1.endpoints import router as v1_router
from app.api.v1.health import router as health_router
from app.api.v1.internal import router as internal_router
from app.core.config import Settings
from app.core.errors import rfc9457_error
from app.core.lifecycle import lifecycle
from app.core.observability import RequestIdMiddleware, setup_logging
from app.services import cache

setup_logging(Settings().LOG_LEVEL)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    lifecycle.force_mode("running")
    logger.info("Extractor lifecycle started in running mode")
    yield
    try:
        remaining = await lifecycle.drain(Settings().SHUTDOWN_DRAIN_TIMEOUT)
        logger.info("Extractor lifespan shutdown complete (remaining_active_extractions=%d)", remaining)
    finally:
        cache.close()


app = FastAPI(
    title="PDF Text Extraction Service",
    description="Microservice that extracts text from PDF documents via raw PDF bytes or multipart upload",
    version="1.0.0",
    lifespan=lifespan,
)


app.add_middleware(RequestIdMiddleware)


@app.exception_handler(HTTPException)
async def rfc9457_http_exception_handler(request: Request, exc: HTTPException):
    """Convert HTTPException to RFC 9457 Problem Details format.

    Ensures error fields (type, title, status, detail) appear at the top level
    of the response body, not nested under a "detail" key.
    """
    error_detail = rfc9457_error(
        status_code=exc.status_code,
        title=exc.detail if isinstance(exc.detail, str) else exc.detail.get("title", "Error"),
        detail=exc.detail if isinstance(exc.detail, str) else exc.detail.get("detail", str(exc.detail)),
        instance=str(request.url.path),
    )
    return JSONResponse(
        status_code=exc.status_code,
        content=error_detail,
        headers=getattr(exc, "headers", None),
    )


app.include_router(v1_router)
app.include_router(v1_router, prefix="/api/v1", include_in_schema=False)
app.include_router(health_router)
app.include_router(internal_router)
