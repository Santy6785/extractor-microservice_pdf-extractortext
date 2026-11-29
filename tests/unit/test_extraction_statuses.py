"""Cache statuses reported by extraction: trace/metrics reflect the real outcome."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.metrics import metrics
from app.dtos.extraction import ExtractResponse
from app.infrastructure.pdf_reader import InfraExtractionError
from app.services import cache
from app.services.extraction import extract_pdf_text

PDF_DIR = Path(__file__).resolve().parents[2] / "tests" / "stress" / "pdfs"


def _real_pdf() -> bytes:
    return sorted(PDF_DIR.glob("*.pdf"))[0].read_bytes()


class _FakeBackend:
    def __init__(self, lookup_status: str = "miss", store_status: str = "ok") -> None:
        self.lookup_status = lookup_status
        self.store_status = store_status
        self.stored: dict[str, ExtractResponse] = {}

    def lookup(self, key: str):
        return None, self.lookup_status

    def store(self, key: str, value: ExtractResponse, ttl: float | None = None) -> str:
        self.stored[key] = value
        return self.store_status

    def status(self) -> str:
        return "redis:degraded"


@pytest.fixture(autouse=True)
def _reset_metrics():
    metrics.reset()
    yield
    metrics.reset()


def _counts() -> dict:
    return metrics.snapshot()["cache"]


def test_lookup_error_is_reported_as_error(monkeypatch):
    backend = _FakeBackend(lookup_status="error", store_status="ok")
    monkeypatch.setattr(cache, "get_backend", lambda settings=None: backend)
    assert isinstance(extract_pdf_text(_real_pdf()), ExtractResponse)
    counts = _counts()
    assert counts["error"] == 1
    assert counts["miss"] == 0


def test_lookup_bypass_and_store_bypass_reported_as_bypass(monkeypatch):
    backend = _FakeBackend(lookup_status="bypass", store_status="bypass")
    monkeypatch.setattr(cache, "get_backend", lambda settings=None: backend)
    extract_pdf_text(_real_pdf())
    assert _counts()["bypass"] == 1


def test_store_error_reported_as_error(monkeypatch):
    backend = _FakeBackend(lookup_status="miss", store_status="error")
    monkeypatch.setattr(cache, "get_backend", lambda settings=None: backend)
    extract_pdf_text(_real_pdf())
    assert _counts()["error"] == 1


def test_local_backend_miss_then_hit(monkeypatch):
    monkeypatch.setattr(cache, "get_backend", lambda settings=None: cache._local_backend)
    cache.clear()
    pdf = _real_pdf()
    first = extract_pdf_text(pdf)
    second = extract_pdf_text(pdf)
    assert first.content == second.content
    counts = _counts()
    assert counts["miss"] == 1
    assert counts["hit"] == 1


def test_extraction_error_is_not_cached_and_retried(monkeypatch):
    backend = _FakeBackend()
    monkeypatch.setattr(cache, "get_backend", lambda settings=None: backend)
    for _ in range(2):
        with pytest.raises(InfraExtractionError):
            extract_pdf_text(b"not a pdf")
    assert backend.stored == {}
    assert cache.inflight._inflight == {}
