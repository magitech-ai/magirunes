# ruff: noqa: E501
"""Behavioral equivalence for the DeepSeek Fetch API provider.

Expected results and messages are taken from the pinned reference
``packages/web/web-deepseek-api/tests/fetch.spec.ts``.
"""

from __future__ import annotations

import pytest

from mth_components.web_deepseek.fetch_api import (
    DEEPSEEK_FETCH_API_PROVIDER_ID,
    DeepSeekFetchApiProvider,
)
from mth_components.web_deepseek.transport import DeepSeekWebAuth, DeepSeekWebGuidance

from .conftest import FakeSignal, KeySource, capture, response

BASE = "https://api.deepseek.test/api/v1/tools"
GUIDANCE = DeepSeekWebGuidance(
    subject="Fetch",
    plugin="web-deepseek-api",
    custom=True,
    base_url_field="fetchBaseURL",
    api_key_env_field="fetchApiKeyEnv",
)


def provider(post: object) -> DeepSeekFetchApiProvider:
    options = {
        "auth": DeepSeekWebAuth(sources=(KeySource(f"{BASE}/fetch", "ds-key"),)),
        "guidance": GUIDANCE,
        "http_post": post,
    }
    return DeepSeekFetchApiProvider(lambda: options)


def test_id() -> None:
    assert DEEPSEEK_FETCH_API_PROVIDER_ID == "deepseek-fetch-api"


@pytest.mark.asyncio
async def test_fetch_mirrors_reference() -> None:
    post, calls = capture(
        response({"title": "Example", "content": "# Article\n\nBody"})
    )
    result = await provider(post).fetch({"url": "https://example.com/article"})
    assert result == {
        "url": "https://example.com/article",
        "statusCode": 200,
        "body": {"kind": "text", "content": "# Article\n\nBody"},
        "truncated": False,
    }
    assert calls[0]["url"] == f"{BASE}/fetch"
    assert calls[0]["body"] == {"url": "https://example.com/article"}
    assert calls[0]["headers"]["authorization"] == "Bearer ds-key"
    assert "anthropic-version" not in calls[0]["headers"]


@pytest.mark.parametrize(
    "payload", [None, {}, {"title": "", "content": None}, {"content": 1}]
)
@pytest.mark.asyncio
async def test_malformed_response(payload: object) -> None:
    with pytest.raises(Exception) as raised:
        await provider(capture(response(payload))[0]).fetch(
            {"url": "https://example.com"}
        )
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"


@pytest.mark.parametrize(
    "status", [400, 401, 402, 403, 404, 408, 413, 429, 500, 502, 503, 504]
)
@pytest.mark.asyncio
async def test_http_status(status: int) -> None:
    with pytest.raises(Exception, match=f"HTTP {status}"):
        await provider(
            capture(response({"error": {"message": "request failed"}}, status))[0]
        ).fetch({"url": "https://example.com"})


@pytest.mark.asyncio
async def test_endpoint_guidance() -> None:
    with pytest.raises(Exception) as raised:
        await provider(
            capture(response({"error": {"message": "not found"}}, 404))[0]
        ).fetch({"url": "https://example.com"})
    assert getattr(raised.value, "message", None) == (
        "DeepSeek API error (HTTP 404): not found\n\n"
        f'The web request used endpoint "{BASE}/fetch". '
        "Fetch sends the API key under web-deepseek-api.fetchApiKeyEnv to web-deepseek-api.fetchBaseURL. "
        "If that endpoint is not intended, guide the user to correct web-deepseek-api.fetchBaseURL and "
        "web-deepseek-api.fetchApiKeyEnv, or to remove both so Fetch uses the DeepSeek credential of the "
        "conversation. Only the user should choose or change the endpoint."
    )


@pytest.mark.asyncio
async def test_pre_dispatch_abort() -> None:
    post, calls = capture(response({"content": "body"}))
    signal = FakeSignal()
    signal.abort()
    with pytest.raises(Exception) as raised:
        await provider(post).fetch({"url": "https://example.com"}, signal)
    assert getattr(raised.value, "code", None) == "WEB_ABORTED"
    assert calls == []


def test_availability() -> None:
    post = capture(response({"content": "x"}))[0]
    assert provider(post).available() is True
    empty = DeepSeekFetchApiProvider(
        lambda: {
            "auth": DeepSeekWebAuth(sources=()),
            "guidance": GUIDANCE,
            "http_post": post,
        }
    )
    assert empty.available() is False


@pytest.mark.asyncio
async def test_ready() -> None:
    post = capture(response({"content": "x"}))[0]
    assert await provider(post).ready() is True
    empty = DeepSeekFetchApiProvider(
        lambda: {
            "auth": DeepSeekWebAuth(sources=(KeySource(f"{BASE}/fetch", None),)),
            "guidance": GUIDANCE,
            "http_post": post,
        }
    )
    assert await empty.ready() is False
