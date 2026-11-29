"""Unit tests for app.core.trace."""

from __future__ import annotations

from app.core.trace import ALLOWED_TRACE_FIELDS, normalize_route, set_trace_field, trace_buffer


def test_normalize_route_extract():
    assert normalize_route("/extract") == "/extract"


def test_normalize_route_api_v1_extract():
    assert normalize_route("/api/v1/extract") == "/api/v1/extract"


def test_normalize_route_health():
    assert normalize_route("/health") == "health"
    assert normalize_route("/health/ready") == "health"
    assert normalize_route("/health/live") == "health"


def test_normalize_route_internal():
    assert normalize_route("/internal/trace") == "internal"
    assert normalize_route("/internal/metrics") == "internal"


def test_normalize_route_other():
    assert normalize_route("/otra/cosa") == "other"
    assert normalize_route("/foo/bar") == "other"
    assert normalize_route("/") == "other"


def test_set_trace_field_without_context_does_not_fail():
    set_trace_field("cache", "hit")
    set_trace_field("error_kind", "corrupt")


def test_trace_buffer_capacity_and_order():
    tb = trace_buffer
    tb.clear()
    tb.add({"request_id": "a", "method": "GET", "route": "/health", "status": 200, "duration_ms": 1.0})
    tb.add({"request_id": "b", "method": "POST", "route": "/extract", "status": 200, "duration_ms": 2.0})
    items = tb.list(10)
    assert len(items) == 2
    assert items[0]["request_id"] == "b"
    assert items[1]["request_id"] == "a"


def test_trace_buffer_respects_capacity():
    tb = trace_buffer
    tb.clear()
    for i in range(5):
        tb.add({"request_id": f"r{i}", "method": "GET", "route": "/health", "status": 200, "duration_ms": 1.0})
    items = tb.list(10)
    assert len(items) == 5


def test_trace_buffer_add_discards_extra_fields():
    tb = trace_buffer
    tb.clear()
    tb.add({
        "request_id": "r1",
        "method": "GET",
        "route": "/health",
        "status": 200,
        "duration_ms": 1.0,
        "cache": "hit",
        "error_kind": None,
        "forbidden_field": "should_not_appear",
        "another_bad": "nope",
    })
    items = tb.list(10)
    assert len(items) == 1
    assert "forbidden_field" not in items[0]
    assert "another_bad" not in items[0]
    assert "cache" in items[0]
    assert "error_kind" in items[0]


def test_allowed_trace_fields():
    assert "request_id" in ALLOWED_TRACE_FIELDS
    assert "method" in ALLOWED_TRACE_FIELDS
    assert "route" in ALLOWED_TRACE_FIELDS
    assert "status" in ALLOWED_TRACE_FIELDS
    assert "duration_ms" in ALLOWED_TRACE_FIELDS
    assert "cache" in ALLOWED_TRACE_FIELDS
    assert "error_kind" in ALLOWED_TRACE_FIELDS
