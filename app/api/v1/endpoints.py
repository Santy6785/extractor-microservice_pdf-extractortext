"""API endpoints for PDF text extraction microservice.

This version follows the updated specification:
- No router prefix; the router is mounted at the root and also aliased under /api/v1.
- Concurrency control uses settings.extract_concurrency and settings.extract_queue_timeout.
- Bounded waiting queue uses settings.extract_max_queue.
- Handles three content types: multipart/form-data with a `file` field, `application/pdf`, and `application/octet-stream`.
- Returns RFC 9457 compliant errors.
- Graceful shutdown: rejects new extractions when shutting down, tracks active extractions.
"""

import asyncio
import time
from fastapi import APIRouter, Request, HTTPException, status
from fastapi.responses import JSONResponse
from app.core.errors import rfc9457_error
from app.core.config import Settings
from app.core.lifecycle import lifecycle
from app.core.metrics import metrics
from app.core.signals import is_shutting_down
from app.core.trace import set_trace_field
from app.dtos.extraction import ExtractResponse
from app.infrastructure.pdf_reader import InfraExtractionError
from app.services.extraction import extract_pdf_text

settings = Settings()

router = APIRouter(tags=["pdf-extraction"])  # No prefix

_semaphore = asyncio.Semaphore(settings.extract_concurrency)
_esperando: int = 0


def _fail(kind: str, status_code: int, title: str, detail: str, headers: dict | None = None) -> HTTPException:
    set_trace_field("error_kind", kind)
    metrics.inc_error(kind)
    return HTTPException(status_code=status_code, detail=rfc9457_error(status_code, title, detail), headers=headers)


async def _read_pdf(request: Request) -> bytes:
    ct = request.headers.get("content-type", "").lower()
    if ct.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise _fail("bad_request", 400, "Bad Request", "Missing multipart field 'file'")
        return await upload.read()
    if ct.startswith(("application/pdf", "application/octet-stream")):
        return await request.body()
    raise _fail("unsupported_media_type", 415, "Unsupported Media Type", "Use multipart/form-data, application/pdf or application/octet-stream")


@router.post("/extract", response_model=ExtractResponse)
async def extract_endpoint(request: Request) -> ExtractResponse:
    global _esperando

    # Rechazar nuevas extracciones si el servicio está apagando
    if is_shutting_down():
        raise _fail("shutting_down", 503, "Service Unavailable", "Extractor is shutting down, new extractions are not accepted", headers={"Retry-After": "5"})
    if not lifecycle.is_accepting():
        raise _fail("paused", 503, "Service Unavailable", "Extractor is paused; retry later", headers={"Retry-After": "5"})

    max_bytes = settings.PDF_MAX_FILE_SIZE_MB * 1024 * 1024
    # Early rejection: refuse by declared Content-Length before queueing or reading the body.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise _fail("too_large", 413, "Payload Too Large", f"PDF exceeds {settings.PDF_MAX_FILE_SIZE_MB} MB")
    if not _semaphore.locked():
        await _semaphore.acquire()
    else:
        if settings.extract_max_queue > 0 and _esperando >= settings.extract_max_queue:
            raise _fail("queue_full", 429, "Too Many Requests", "Queue is full", headers={"Retry-After": "1"})
        _esperando += 1
        try:
            await asyncio.wait_for(_semaphore.acquire(), timeout=settings.extract_queue_timeout)
        except asyncio.TimeoutError:
            raise _fail("queue_timeout", 429, "Too Many Requests", "Queue timeout", headers={"Retry-After": "1"})
        finally:
            _esperando -= 1

    lifecycle.enter()
    try:
        pdf_bytes = await _read_pdf(request)
        # Chunked uploads have no Content-Length: enforce the limit on the actual body too.
        if len(pdf_bytes) > max_bytes:
            raise _fail("too_large", 413, "Payload Too Large", f"PDF exceeds {settings.PDF_MAX_FILE_SIZE_MB} MB")
        if not pdf_bytes.startswith(b"%PDF-"):
            raise _fail("bad_request", 400, "Bad Request", "Not a PDF (missing %PDF- header)")
        t0 = time.perf_counter()
        result = await asyncio.to_thread(extract_pdf_text, pdf_bytes)
        metrics.observe_extract(time.perf_counter() - t0)
        return result
    except HTTPException:
        raise
    except InfraExtractionError as exc:
        kind = "encrypted" if exc.kind == "encrypted" else "corrupt"
        detail = "PDF is password-protected" if exc.kind == "encrypted" else "PDF is corrupt or unreadable"
        raise _fail(kind, 422, "Unprocessable Entity", detail)
    except Exception as exc:
        raise _fail("internal", 400, "Extraction Failed", str(exc))
    finally:
        lifecycle.leave()
        _semaphore.release()
