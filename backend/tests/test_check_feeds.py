"""رصد - اختبارات إعادة المحاولة في فحص حيويّة الخلاصات (scripts/check_feeds.py)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import httpx
import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_feeds.py"
_spec = importlib.util.spec_from_file_location("check_feeds", _SCRIPT)
check_feeds = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_feeds)

RSS_OK = (
    '<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
    "<item><title>خبر</title><link>https://example.com/a</link></item>"
    "</channel></rss>"
)


@pytest.fixture
def no_sleep(monkeypatch):
    """نلغي الانتظار الفعلي ونسجّل المدد المطلوبة."""
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(check_feeds.asyncio, "sleep", fake_sleep)
    return delays


def _client(statuses: list[int], headers: dict | None = None) -> tuple[httpx.AsyncClient, list[int]]:
    """عميل وهمي يردّ بالحالات المعطاة بالترتيب، ثم 200 بخلاصة سليمة."""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        idx = len(calls) - 1
        if idx < len(statuses):
            return httpx.Response(statuses[idx], headers=headers or {})
        return httpx.Response(200, text=RSS_OK)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), calls


async def _run_check(client: httpx.AsyncClient) -> dict:
    import asyncio

    async with client:
        return await check_feeds.check(client, asyncio.Semaphore(1), "nuclear_watch", "feed", "https://feed.test/rss")


@pytest.mark.asyncio
async def test_transient_429_then_ok_is_alive(no_sleep):
    client, calls = _client([429])
    result = await _run_check(client)
    assert result["ok"] is True
    assert len(calls) == 2
    assert no_sleep == [check_feeds.RETRY_DELAYS[0]]


@pytest.mark.asyncio
async def test_retry_after_header_is_honored_and_capped(no_sleep):
    client, _ = _client([429, 503], headers={"Retry-After": "120"})
    result = await _run_check(client)
    assert result["ok"] is True
    assert no_sleep == [check_feeds.MAX_RETRY_AFTER, check_feeds.MAX_RETRY_AFTER]


@pytest.mark.asyncio
async def test_persistent_429_is_still_reported_dead(no_sleep):
    client, calls = _client([429, 429, 429])
    result = await _run_check(client)
    assert result["ok"] is False
    assert result["detail"] == "HTTP 429"
    assert len(calls) == 1 + len(check_feeds.RETRY_DELAYS)


@pytest.mark.asyncio
async def test_404_is_not_retried(no_sleep):
    client, calls = _client([404])
    result = await _run_check(client)
    assert result["ok"] is False
    assert result["detail"] == "HTTP 404"
    assert len(calls) == 1
    assert no_sleep == []
