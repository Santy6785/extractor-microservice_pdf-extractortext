"""Integration tests for health probe endpoints."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import health as health_module
from app.api.v1 import endpoints
from app.core.lifecycle import lifecycle
from app.infrastructure import pdf_reader
from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_health_live(client):
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_health_compat(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_health_ready_running(client):
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["lifecycle"] == "running"


def test_health_ready_pymupdf_unavailable(client, monkeypatch):
    monkeypatch.setattr(pdf_reader, "is_available", lambda: False)
    resp = client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.headers.get("retry-after") == "5"
    body = resp.json()
    assert body["status"] == 503
    assert "pymupdf unavailable" in body["detail"]


def test_health_ready_paused(client):
    lifecycle.pause()
    try:
        resp = client.get("/health/ready")
        assert resp.status_code == 503
        body = resp.json()
        assert body["lifecycle"] == "paused"
        assert "paused" in body["detail"]
    finally:
        lifecycle.resume()


def test_health_ready_timeout(client, monkeypatch):
    health_module.settings.READY_CHECK_TIMEOUT = 0.05

    def slow_is_available():
        import time
        time.sleep(1)
        return True

    monkeypatch.setattr(pdf_reader, "is_available", slow_is_available)
    try:
        resp = client.get("/health/ready")
        assert resp.status_code == 503
        assert resp.headers.get("retry-after") == "5"
    finally:
        health_module.settings.READY_CHECK_TIMEOUT = 1.0


def test_health_ready_draining_returns_503(client):
    lifecycle.start_draining()
    try:
        resp = client.get("/health/ready")
        assert resp.status_code == 503
        body = resp.json()
        assert body["lifecycle"] == "draining"
        assert "shutting down" in body["detail"]
    finally:
        lifecycle.force_mode("running")
