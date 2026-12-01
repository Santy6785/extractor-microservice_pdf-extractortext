"""Tests for the Grype exception policy and generated ignore file."""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest


MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "security_exceptions.py"
SPEC = importlib.util.spec_from_file_location("security_exceptions", MODULE_PATH)
security_exceptions = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(security_exceptions)


def _entry(**overrides):
    entry = {
        "id": "EXC-TEST",
        "vulnerability": "CVE-2026-1234",
        "package": {"name": "libexample", "version": "1.2.3"},
        "justification": "No upstream fix is available; exposure is tracked.",
        "owner": "Security Team",
        "created": "2026-01-01",
        "expires": "2026-04-01",
    }
    entry.update(overrides)
    return entry


def test_exception_with_90_day_validity_is_active():
    errors, expired, active = security_exceptions.validate(
        [_entry()], date(2026, 1, 1)
    )

    assert errors == []
    assert expired == []
    assert len(active) == 1


def test_exception_over_90_days_is_rejected():
    errors, expired, active = security_exceptions.validate(
        [_entry(expires="2026-04-02")], date(2026, 1, 1)
    )

    assert any("supera 90 días" in error for error in errors)
    assert expired == []
    assert active == []


def test_expired_exception_is_reported_and_not_rendered():
    errors, expired, active = security_exceptions.validate(
        [_entry()], date(2026, 4, 2)
    )

    assert errors == []
    assert len(expired) == 1
    assert active == []


def test_future_creation_date_is_rejected():
    errors, expired, active = security_exceptions.validate(
        [_entry(created="2026-01-02", expires="2026-04-01")],
        date(2026, 1, 1),
    )

    assert any("created" in error and "futuro" in error for error in errors)
    assert expired == []
    assert active == []


def test_required_owner_and_justification_are_enforced():
    entry = _entry()
    entry.pop("owner")
    entry.pop("justification")

    errors, expired, active = security_exceptions.validate(
        [entry], date(2026, 1, 1)
    )

    assert any("owner" in error for error in errors)
    assert any("justification" in error for error in errors)
    assert expired == []
    assert active == []


def test_duplicate_exception_ids_are_rejected():
    errors, expired, active = security_exceptions.validate(
        [_entry(), _entry(vulnerability="CVE-2026-5678")],
        date(2026, 1, 1),
    )

    assert any("id duplicado" in error for error in errors)
    assert expired == []
    assert len(active) == 2


def test_check_detects_generated_grype_file_drift(tmp_path, monkeypatch):
    source = tmp_path / "exceptions.json"
    output = tmp_path / ".grype.yaml"
    entries = [_entry()]
    source.write_text(json.dumps({"exceptions": entries}), encoding="utf-8")
    monkeypatch.setattr(security_exceptions, "SOURCE", source)
    monkeypatch.setattr(security_exceptions, "OUTPUT", output)

    output.write_text(
        security_exceptions.render(entries[0:1]), encoding="utf-8"
    )
    assert security_exceptions.main(
        ["--check", "--today", "2026-01-02"]
    ) == 0

    output.write_text("ignore: []\n", encoding="utf-8")
    assert security_exceptions.main(
        ["--check", "--today", "2026-01-02"]
    ) == 1
