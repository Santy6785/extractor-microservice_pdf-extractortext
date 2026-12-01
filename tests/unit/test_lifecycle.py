"""Unit tests for app.core.lifecycle."""

from __future__ import annotations

import asyncio

import pytest

from app.core.lifecycle import Lifecycle, LifecycleConflict, lifecycle


def test_pause_and_resume_from_running():
    lc = Lifecycle()
    assert lc.is_accepting() is True
    lc.pause()
    assert lc.mode == "paused"
    assert lc.is_accepting() is False
    lc.resume()
    assert lc.mode == "running"
    assert lc.is_accepting() is True


def test_pause_from_draining_raises():
    lc = Lifecycle()
    lc.start_draining()
    assert lc.mode == "draining"
    with pytest.raises(LifecycleConflict):
        lc.pause()


def test_resume_from_draining_raises():
    lc = Lifecycle()
    lc.start_draining()
    with pytest.raises(LifecycleConflict):
        lc.resume()


def test_start_draining_idempotent():
    lc = Lifecycle()
    lc.start_draining()
    lc.start_draining()
    assert lc.mode == "draining"


def test_force_mode():
    lc = Lifecycle()
    lc.force_mode("draining")
    assert lc.mode == "draining"
    lc.force_mode("running")
    assert lc.mode == "running"


def test_enter_and_leave():
    lc = Lifecycle()
    assert lc.active == 0
    lc.enter()
    assert lc.active == 1
    lc.enter()
    assert lc.active == 2
    lc.leave()
    assert lc.active == 1
    lc.leave()
    assert lc.active == 0
    lc.leave()
    assert lc.active == 0


def test_reset():
    lc = Lifecycle()
    lc.pause()
    lc.enter()
    lc.enter()
    assert lc.mode == "paused"
    assert lc.active == 2
    lc.reset()
    assert lc.mode == "running"
    assert lc.active == 0


@pytest.mark.asyncio
async def test_drain_with_active_returns_active():
    lc = Lifecycle()
    lc.enter()
    remaining = await lc.drain(0.05)
    assert remaining == 1


@pytest.mark.asyncio
async def test_drain_with_zero_active_returns_zero_immediately():
    lc = Lifecycle()
    remaining = await lc.drain(0.05)
    assert remaining == 0


def test_global_lifecycle_defaults():
    assert lifecycle.mode == "running"
    assert lifecycle.active == 0


@pytest.mark.asyncio
async def test_drain_waits_until_active_extraction_finishes():
    lc = Lifecycle()
    lc.enter()

    drain_task = asyncio.create_task(lc.drain(0.5))
    await asyncio.sleep(0.05)
    assert not drain_task.done()

    lc.leave()
    assert await drain_task == 0
