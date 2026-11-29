"""Integration tests for queue saturation (429 queue_full and queue_timeout)."""

from __future__ import annotations

import asyncio
import os

import pytest
from httpx import AsyncClient, ASGITransport

from app.api.v1 import endpoints
from app.core.lifecycle import lifecycle
from app.main import app


pdf_dir = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "stress", "pdfs")
)
real_pdf_path = os.path.join(pdf_dir, "2020-Scrum-Guide-Spanish-Latin-South-American.pdf")


def _pdf_bytes() -> bytes:
    if os.path.isfile(real_pdf_path):
        with open(real_pdf_path, "rb") as f:
            return f.read()
    return (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj "
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj "
        b"3 0 obj<</Type/Page/MediaBox[0 0 72 72]/Parent 2 0 R>>endobj\n"
        b"xref\n0 4\n0000000000 65535 f\n0000000010 00000 n\n"
        b"0000000060 00000 n\n0000000120 00000 n\ntrailer<</Size 4/Root 1 0 R>>\n"
        b"startxref\n190\n%%EOF"
    )


@pytest.mark.asyncio
async def test_queue_full_returns_429():
    orig_max_queue = endpoints.settings.extract_max_queue
    orig_sem = endpoints._semaphore
    orig_esperando = endpoints._esperando

    try:
        endpoints.settings.extract_max_queue = 1
        endpoints.settings.extract_queue_timeout = 5.0
        endpoints._semaphore = asyncio.Semaphore(1)
        endpoints._esperando = 0
        lifecycle.force_mode("running")

        await endpoints._semaphore.acquire()
        assert endpoints._semaphore.locked()

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Second request enters queue
            task2 = asyncio.create_task(
                client.post("/extract", files={"file": ("d2.pdf", _pdf_bytes(), "application/pdf")})
            )
            await asyncio.sleep(0.05)
            assert endpoints._esperando == 1

            # Third request gets 429 immediately
            resp3 = await client.post("/extract", files={"file": ("d3.pdf", _pdf_bytes(), "application/pdf")})
            assert resp3.status_code == 429
            body3 = resp3.json()
            assert body3["title"] == "Too Many Requests"

            # Release semaphore so task2 can finish
            endpoints._semaphore.release()
            resp2 = await task2
            assert resp2.status_code == 200
    finally:
        endpoints.settings.extract_max_queue = orig_max_queue
        endpoints._semaphore = orig_sem
        endpoints._esperando = orig_esperando
        lifecycle.force_mode("running")


@pytest.mark.asyncio
async def test_queue_timeout_returns_429():
    orig_max_queue = endpoints.settings.extract_max_queue
    orig_timeout = endpoints.settings.extract_queue_timeout
    orig_sem = endpoints._semaphore
    orig_esperando = endpoints._esperando

    try:
        endpoints.settings.extract_max_queue = 5
        endpoints.settings.extract_queue_timeout = 5.0
        endpoints._semaphore = asyncio.Semaphore(1)
        endpoints._esperando = 0
        lifecycle.force_mode("running")

        await endpoints._semaphore.acquire()
        assert endpoints._semaphore.locked()

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Second request enters queue (5s timeout)
            task2 = asyncio.create_task(
                client.post("/extract", files={"file": ("d2.pdf", _pdf_bytes(), "application/pdf")})
            )
            await asyncio.sleep(0.05)
            assert endpoints._esperando == 1

            # Third request: short timeout, should time out quickly
            endpoints.settings.extract_queue_timeout = 0.05
            resp3 = await client.post("/extract", files={"file": ("d3.pdf", _pdf_bytes(), "application/pdf")})
            assert resp3.status_code == 429
            body3 = resp3.json()
            assert body3["detail"] == "Queue timeout"
            assert body3["title"] == "Too Many Requests"

            # Restore timeout so task2 can complete
            endpoints.settings.extract_queue_timeout = 5.0
            endpoints._semaphore.release()
            resp2 = await task2
            assert resp2.status_code == 200
    finally:
        endpoints.settings.extract_max_queue = orig_max_queue
        endpoints.settings.extract_queue_timeout = orig_timeout
        endpoints._semaphore = orig_sem
        endpoints._esperando = orig_esperando
        lifecycle.force_mode("running")
