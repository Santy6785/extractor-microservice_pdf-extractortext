"""PDF text extraction business logic service.

Orchestrates: binary PDF bytes -> pymupdf infrastructure adapter -> Markdown response DTO.

Follows strict N-layers architecture: Presentation -> Services -> Infrastructure.
The service layer does NOT import from infrastructure directly beyond the
abstract interface contract - it uses the infrastructure adapter as a dependency.

Does NOT import FastAPI or Starlette.
"""

from __future__ import annotations

import logging

from app.core.config import Settings
from app.core.metrics import metrics
from app.core.trace import set_trace_field
from app.dtos.extraction import ExtractResponse
from app.infrastructure.pdf_reader import InfraExtractionError, extract_text
from app.services import cache
from app.services.markdown import to_markdown

logger = logging.getLogger(__name__)

# When lookup and store both degrade, report the most severe status.
_SEVERITY = {"ok": 0, "miss": 0, "bypass": 1, "error": 2}


def _extract_markdown(raw_bytes: bytes) -> ExtractResponse:
    try:
        extracted_text, page_count = extract_text(raw_bytes)
    except InfraExtractionError:
        raise
    except Exception as exc:
        raise InfraExtractionError(f"PDF text extraction failed: {exc}") from exc
    content = to_markdown(extracted_text or "")
    return ExtractResponse(content=content, page_count=page_count)


def _safe_store(backend: cache.CacheBackend, key: str, response: ExtractResponse, ttl: float | None) -> str:
    try:
        return backend.store(key, response, ttl=ttl)
    except Exception as exc:  # defensive: backends should not raise
        logger.warning("cache store failed: %s", exc)
        return "error"


def _record(status: str) -> None:
    set_trace_field("cache", status)
    metrics.inc_cache(status)


def extract_pdf_text(pdf_bytes: bytes) -> ExtractResponse:
    """Extract text from a binary PDF document and convert to Markdown.

    Uses the configured cache backend with single-flight coordination.
    Redis failures degrade to a plain extraction. Extraction errors are never cached.

    Raises:
        InfraExtractionError: If the PDF cannot be decoded or text extraction fails.
    """
    raw_bytes = pdf_bytes if isinstance(pdf_bytes, (bytes, bytearray)) else str(pdf_bytes).encode("utf-8")
    settings = Settings()
    backend = cache.get_backend(settings)

    if backend is None:
        _record("disabled")
        return _extract_markdown(raw_bytes)

    key = cache.make_cache_key(raw_bytes, cache.extractor_version())
    cached, lookup_status = backend.lookup(key)
    if cached is not None:
        _record("hit")
        return cached

    ttl = settings.EXTRACT_CACHE_TTL if settings.EXTRACT_CACHE_TTL > 0 else None
    store_status = ["ok"]

    def compute() -> ExtractResponse:
        response = _extract_markdown(raw_bytes)
        store_status[0] = _safe_store(backend, key, response, ttl)
        return response

    result, flight = cache.inflight.run(key, compute)
    if flight == "coalesced":
        _record("coalesced")
    else:
        worst = max((lookup_status, store_status[0]), key=lambda s: _SEVERITY.get(s, 0))
        _record("miss" if worst == "ok" else worst)
    return result
