"""Integration tests for trace and metrics on /extract."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import internal as internal_module
from app.core.lifecycle import lifecycle
from app.core.trace import trace_buffer
from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def _make_pdf_bytes() -> bytes:
    pdf_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "stress", "pdfs")
    )
    path = os.path.join(pdf_dir, "Filosofia_Lean.pdf")
    with open(path, "rb") as f:
        return f.read()


def test_invalid_pdf_returns_422_and_trace(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    trace_buffer.clear()

    resp = client.post(
        "/extract",
        files={"file": ("bad.pdf", b"%PDF-1.4 garbage", "application/pdf")},
    )
    assert resp.status_code == 422

    # Check trace buffer
    resp_trace = client.get(
        "/internal/trace",
        headers={"x-internal-token": "test-token"},
    )
    assert resp_trace.status_code == 200
    items = resp_trace.json()["items"]
    assert len(items) >= 1
    last = items[0]
    assert last["route"] == "/extract"
    assert last["status"] == 422
    assert last["error_kind"] == "corrupt"

    # Ensure no PDF content leaked
    for item in items:
        assert "%PDF" not in str(item)


def test_cache_miss_then_hit(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    trace_buffer.clear()
    from app.services import cache
    cache.default_cache.clear()
    cache.default_cache.reset_stats()

    pdf_bytes = _make_pdf_bytes()

    # First request: cache miss
    resp1 = client.post(
        "/extract",
        files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp1.status_code == 200

    # Second request: cache hit
    resp2 = client.post(
        "/extract",
        files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp2.status_code == 200

    # Check trace
    resp_trace = client.get(
        "/internal/trace",
        headers={"x-internal-token": "test-token"},
    )
    assert resp_trace.status_code == 200
    items = resp_trace.json()["items"]
    extract_items = [it for it in items if it["route"] == "/extract"]
    assert len(extract_items) >= 2

    # Find the miss and hit
    caches = [it.get("cache") for it in extract_items if it.get("cache")]
    assert "miss" in caches
    assert "hit" in caches

    # Check metrics
    resp_metrics = client.get(
        "/internal/metrics",
        headers={"x-internal-token": "test-token"},
    )
    assert resp_metrics.status_code == 200
    mbody = resp_metrics.json()
    assert mbody["http_requests"]["/extract 200"] >= 2
    assert mbody["cache"]["hits"] >= 1
