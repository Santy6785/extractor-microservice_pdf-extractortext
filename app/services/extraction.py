"""PDF text extraction business logic service.

Orchestrates: binary PDF bytes -> pymupdf infrastructure adapter -> Markdown response DTO.

Follows strict N-layers architecture: Presentation -> Services -> Infrastructure.
The service layer does NOT import from infrastructure directly beyond the
abstract interface contract - it uses the infrastructure adapter as a dependency.

Does NOT import FastAPI or Starlette.
"""

from __future__ import annotations

from app.core.trace import set_trace_field
from app.core.metrics import metrics
from app.dtos.extraction import ExtractResponse
from app.infrastructure.pdf_reader import InfraExtractionError, extract_text
from app.services import cache
from app.services.cache import extractor_version, get_backend, inflight, make_cache_key
from app.services.markdown import to_markdown


def extract_pdf_text(pdf_bytes: bytes) -> ExtractResponse:
    """Extract text from a binary PDF document and convert to Markdown.

    Uses the configured cache backend (local LRU, Redis, or none) with
    single-flight coordination. Extraction errors are never cached.

    Args:
        pdf_bytes: Raw PDF file bytes.

    Returns:
        ExtractResponse DTO with the extracted text in Markdown format
        and the page count.

    Raises:
        InfraExtractionError: If the PDF cannot be decoded or text extraction fails.
    """
    raw_bytes = pdf_bytes if isinstance(pdf_bytes, (bytes, bytearray)) else str(pdf_bytes).encode("utf-8")
    version = extractor_version()
    key = make_cache_key(raw_bytes, version)

    backend = get_backend()

    if backend is None:
        set_trace_field("cache", "disabled")
        metrics.inc_cache("disabled")
    else:
        cached = backend.get(key)
        if cached is not None:
            set_trace_field("cache", "hit")
            metrics.inc_cache("hit")
            return cached

    def compute() -> ExtractResponse:
        try:
            extracted_text, page_count = extract_text(raw_bytes)
        except InfraExtractionError:
            raise
        except Exception as exc:
            raise InfraExtractionError(f"PDF text extraction failed: {exc}") from exc

        content = to_markdown(extracted_text or "")
        response = ExtractResponse(content=content, page_count=page_count)
        if backend is not None:
            ttl = None
            from app.core.config import Settings

            settings = Settings()
            if settings.EXTRACT_CACHE_TTL and settings.EXTRACT_CACHE_TTL > 0:
                ttl = settings.EXTRACT_CACHE_TTL
            backend.put(key, response, ttl=ttl)
        return response

    if backend is None:
        set_trace_field("cache", "disabled")
        metrics.inc_cache("disabled")
        return compute()

    result, status = inflight.run(key, compute)
    set_trace_field("cache", status)
    metrics.inc_cache(status)
    return result
