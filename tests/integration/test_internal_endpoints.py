"""Integration tests for internal endpoints."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import internal as internal_module
from app.api.v1 import endpoints
from app.core.lifecycle import lifecycle
from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_internal_trace_no_token_returns_404(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "")
    resp = client.get("/internal/trace")
    assert resp.status_code == 404


def test_internal_trace_no_header_returns_401(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    resp = client.get("/internal/trace")
    assert resp.status_code == 401


def test_internal_trace_wrong_header_returns_401(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    resp = client.get("/internal/trace", headers={"x-internal-token": "wrong"})
    assert resp.status_code == 401


def test_internal_trace_correct_token_returns_200(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    resp = client.get("/internal/trace", headers={"x-internal-token": "test-token"})
    assert resp.status_code == 200
    body = resp.json()
    assert "capacity" in body
    assert "items" in body


def test_internal_lifecycle_pause(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    resp = client.post("/internal/lifecycle/pause", headers={"x-internal-token": "test-token"})
    assert resp.status_code == 200
    assert resp.json()["lifecycle"] == "paused"
    lifecycle.resume()


def test_internal_lifecycle_resume(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    lifecycle.pause()
    try:
        resp = client.post("/internal/lifecycle/resume", headers={"x-internal-token": "test-token"})
        assert resp.status_code == 200
        assert resp.json()["lifecycle"] == "running"
    finally:
        lifecycle.resume()


def test_internal_lifecycle_shutdown(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    called = []

    def fake_sigterm(delay=0.5):
        called.append(True)

    monkeypatch.setattr(internal_module, "schedule_self_sigterm", fake_sigterm)
    resp = client.post("/internal/lifecycle/shutdown", headers={"x-internal-token": "test-token"})
    assert resp.status_code == 202
    assert resp.json()["lifecycle"] == "draining"
    assert called
    lifecycle.force_mode("running")


def test_internal_resume_while_draining_returns_409(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    lifecycle.start_draining()
    try:
        resp = client.post("/internal/lifecycle/resume", headers={"x-internal-token": "test-token"})
        assert resp.status_code == 409
        assert resp.json()["title"] == "Conflict"
    finally:
        lifecycle.force_mode("running")


def test_extract_503_when_shutting_down(client, monkeypatch):
    monkeypatch.setattr(internal_module.settings, "INTERNAL_TOKEN", "test-token")
    lifecycle.start_draining()
    try:
        resp = client.post(
            "/extract",
            files={"file": ("doc.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
        assert resp.status_code == 503
        assert resp.headers.get("retry-after") == "5"
        body = resp.json()
        assert body["title"] == "Service Unavailable"
    finally:
        lifecycle.force_mode("running")
