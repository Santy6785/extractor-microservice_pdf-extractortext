"""Unit tests for app.core.metrics."""

from __future__ import annotations

from app.core.metrics import metrics


def test_inc_http_and_snapshot():
    metrics.reset()
    metrics.inc_http("/extract", 200)
    metrics.inc_http("/extract", 200)
    metrics.inc_http("/extract", 422)
    snap = metrics.snapshot()
    assert snap["http_requests"]["/extract 200"] == 2
    assert snap["http_requests"]["/extract 422"] == 1


def test_inc_error_and_snapshot():
    metrics.reset()
    metrics.inc_error("corrupt")
    metrics.inc_error("corrupt")
    metrics.inc_error("encrypted")
    snap = metrics.snapshot()
    assert snap["errors"]["corrupt"] == 2
    assert snap["errors"]["encrypted"] == 1


def test_observe_extract_buckets():
    metrics.reset()
    metrics.observe_extract(0.05)
    metrics.observe_extract(0.2)
    metrics.observe_extract(0.6)
    metrics.observe_extract(1.5)
    metrics.observe_extract(60.0)
    snap = metrics.snapshot()["extract_latency"]
    assert snap["count"] == 5
    assert snap["buckets"]["0.1"] == 1
    assert snap["buckets"]["0.25"] == 1
    assert snap["buckets"]["0.5"] == 0
    assert snap["buckets"]["1"] == 1
    assert snap["buckets"]["+Inf"] == 1


def test_snapshot_keys():
    metrics.reset()
    snap = metrics.snapshot()
    assert "http_requests" in snap
    assert "errors" in snap
    assert "extract_latency" in snap
    el = snap["extract_latency"]
    assert "count" in el
    assert "sum_seconds" in el
    assert "max_seconds" in el
    assert "buckets" in el


def test_reset():
    metrics.reset()
    metrics.inc_http("/extract", 200)
    metrics.inc_error("corrupt")
    metrics.observe_extract(0.1)
    metrics.reset()
    snap = metrics.snapshot()
    assert snap["http_requests"] == {}
    assert snap["errors"] == {}
    assert snap["extract_latency"]["count"] == 0
