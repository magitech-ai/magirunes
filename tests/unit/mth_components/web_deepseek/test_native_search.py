"""Behavioral equivalence for the DeepSeek native server-side search provider.

Expected bodies and diagnostics are taken from the pinned reference
``packages/web/web-search-deepseek/src/provider.ts`` and its specs.
"""

from __future__ import annotations

import pytest

from mth_components.web_deepseek.component import SimpleAuthorization
from mth_components.web_deepseek.native_search import (
    DEEPSEEK_DEFAULT_API_VERSION,
    DEEPSEEK_DEFAULT_BASE_URL,
    DEEPSEEK_DEFAULT_MAX_TOKENS,
    DEEPSEEK_DEFAULT_MAX_USES,
    DEEPSEEK_DEFAULT_MODEL,
    DEEPSEEK_PROVIDER_ID,
    DeepSeekSearchProvider,
    citation_snippets,
    map_anthropic_response,
)
from mth_components.web_deepseek.transport import HttpResponse

from .conftest import FakeSignal, capture, response

BASE = DEEPSEEK_DEFAULT_BASE_URL


def options(post: object = None, **overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "apiKey": "ds-key",
        "apiKeyEnv": "DEEPSEEK_API_KEY",
        "authorize": None,
        "baseURL": BASE,
        "model": DEEPSEEK_DEFAULT_MODEL,
        "apiVersion": DEEPSEEK_DEFAULT_API_VERSION,
        "maxTokens": DEEPSEEK_DEFAULT_MAX_TOKENS,
        "maxUses": DEEPSEEK_DEFAULT_MAX_USES,
        "http_post": post,
        "recordRequest": None,
    }
    value.update(overrides)
    return value


def provider(post: object = None, **overrides: object) -> DeepSeekSearchProvider:
    return DeepSeekSearchProvider(lambda: options(post, **overrides))


def search_blocks() -> dict[str, object]:
    return {
        "content": [
            {
                "type": "text",
                "text": "some prose",
                "citations": [
                    {"url": "https://b.test", "cited_text": "snippet for B"},
                    {"url": "https://a.test", "cited_text": "snippet for A"},
                ],
            },
            {
                "type": "web_search_tool_result",
                "content": [
                    {
                        "type": "web_search_result",
                        "url": "https://a.test",
                        "title": "A",
                        "page_age": "2026-01",
                    },
                    {
                        "type": "web_search_result",
                        "url": "https://b.test",
                        "snippet": "own snippet",
                    },
                    {
                        "type": "web_search_result",
                        "url": "https://a.test",
                        "title": "duplicate",
                    },
                ],
            },
        ]
    }


def test_constants_and_id() -> None:
    assert DEEPSEEK_PROVIDER_ID == "deepseek-official"
    assert BASE == "https://api.deepseek.com/anthropic/v1"
    assert DEEPSEEK_DEFAULT_MODEL == "deepseek-v4-flash"
    assert DEEPSEEK_DEFAULT_API_VERSION == "2023-06-01"
    assert DEEPSEEK_DEFAULT_MAX_TOKENS == 4096
    assert DEEPSEEK_DEFAULT_MAX_USES == 5


def test_citation_snippets() -> None:
    assert citation_snippets(search_blocks()["content"]) == {  # type: ignore[arg-type]
        "https://b.test": "snippet for B",
        "https://a.test": "snippet for A",
    }
    assert (
        citation_snippets(
            [{"type": "text", "citations": [{"url": "", "cited_text": "x"}]}]
        )
        == {}
    )


def test_map_response() -> None:
    assert map_anthropic_response(search_blocks()) == {  # type: ignore[arg-type]
        "sources": [
            {
                "url": "https://a.test",
                "title": "A",
                "snippet": "snippet for A",
                "publishedAt": "2026-01",
            },
            {"url": "https://b.test", "snippet": "own snippet"},
        ],
        "truncated": False,
    }
    with pytest.raises(Exception) as raised:
        map_anthropic_response({"content": [{"type": "text", "text": "x"}]})
    assert getattr(raised.value, "message", "").startswith(
        "DeepSeek returned no web_search_tool_result blocks"
    )


def test_availability() -> None:
    assert provider().available() is True
    assert provider(apiKey=None).available() is False
    assert provider(apiKey=None, authorize=lambda *a: None).available() is True
    assert provider(baseURL="not a url").available() is False
    assert provider(baseURL="https://u:p@api.test").available() is False
    assert provider(maxTokens=0).available() is False
    assert provider(maxUses=0).available() is False


@pytest.mark.asyncio
async def test_ready() -> None:
    assert await provider().ready() is True
    assert await provider(apiKey=None).ready() is False
    assert await provider(apiKey=None, authorize=lambda *a: None).ready() is True


@pytest.mark.asyncio
async def test_request_body_and_headers() -> None:
    post, calls = capture(response(search_blocks()))
    recorded: list[dict[str, object]] = []
    await provider(post, recordRequest=recorded.append).search({"query": "what is X"})
    expected_body = {
        "model": "deepseek-v4-flash",
        "max_tokens": 4096,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "Perform a web search for the query: what is X",
                    },
                ],
            }
        ],
        "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}],
        "thinking": {"type": "disabled"},
    }
    assert calls[0]["url"] == f"{BASE}/messages"
    assert calls[0]["body"] == expected_body
    assert calls[0]["headers"]["x-api-key"] == "ds-key"
    assert calls[0]["headers"]["authorization"] == "Bearer ds-key"
    assert calls[0]["headers"]["anthropic-version"] == "2023-06-01"
    assert calls[0]["headers"]["user-agent"] == "deepseek-harness/0.0.1"
    assert recorded == [
        {
            "endpoint": f"{BASE}/messages",
            "apiVersion": "2023-06-01",
            "body": expected_body,
        }
    ]


@pytest.mark.asyncio
async def test_released_account_credential() -> None:
    released = SimpleAuthorization(
        kind="account",
        endpoint=f"{BASE}/messages",
        headers={"x-dsh-auth-token": "account-token"},
    )

    async def authorize(endpoint: str, signal: object = None) -> object:
        assert endpoint == f"{BASE}/messages"
        return released

    post, calls = capture(response(search_blocks()))
    await provider(post, apiKey=None, authorize=authorize).search({"query": "q"})
    assert calls[0]["headers"]["x-dsh-auth-token"] == "account-token"
    assert "x-api-key" not in calls[0]["headers"]


@pytest.mark.asyncio
async def test_missing_credential_message() -> None:
    with pytest.raises(Exception) as raised:
        await provider(apiKey=None).search({"query": "q"})
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_CREDENTIAL_MISSING"
    assert getattr(raised.value, "message", "").startswith(
        'DeepSeek search has no API key for "DEEPSEEK_API_KEY"'
    )


@pytest.mark.asyncio
async def test_authorize_failure() -> None:
    async def authorize(endpoint: str, signal: object = None) -> object:
        raise RuntimeError("storage failed")

    with pytest.raises(Exception) as raised:
        await provider(authorize=authorize).search({"query": "q"})
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"
    assert "credential resolution failed" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_malformed_success_body() -> None:
    with pytest.raises(Exception) as raised:
        await provider(capture(response({"content": []}))[0]).search({"query": "q"})
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"
    assert "no web_search_tool_result" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_http_error_detail() -> None:
    with pytest.raises(Exception) as raised:
        await provider(
            capture(response({"error": {"message": "bad key"}}, 403))[0]
        ).search({"query": "q"})
    assert getattr(raised.value, "message", "").startswith(
        "DeepSeek API error (HTTP 403): bad key"
    )


@pytest.mark.asyncio
async def test_account_401_rejection() -> None:
    rejected: list[str] = []

    async def reject() -> None:
        rejected.append("token")

    async def authorize(endpoint: str, signal: object = None) -> object:
        return SimpleAuthorization(
            kind="account",
            endpoint=endpoint,
            headers={"x-dsh-auth-token": "token"},
            reject=reject,
        )

    with pytest.raises(Exception) as raised:
        await provider(
            capture(response({"error": "invalid token"}, 401))[0],
            apiKey=None,
            authorize=authorize,
        ).search({"query": "q"})
    assert "DeepSeek rejected the account sign-in" in getattr(
        raised.value, "message", ""
    )
    assert rejected == ["token"]


@pytest.mark.asyncio
async def test_api_key_401_keeps_endpoint_guidance() -> None:
    with pytest.raises(Exception) as raised:
        await provider(capture(response({"error": "bad"}, 401))[0]).search(
            {"query": "q"}
        )
    assert "Search endpoint configuration is separate from chat" in getattr(
        raised.value, "message", ""
    )


@pytest.mark.asyncio
async def test_redirect_is_provider_error() -> None:
    with pytest.raises(Exception) as raised:
        await provider(capture(response(None, 307))[0]).search({"query": "q"})
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"


@pytest.mark.asyncio
async def test_network_failure() -> None:
    with pytest.raises(Exception) as raised:
        await provider(capture(RuntimeError("offline"))[0]).search({"query": "q"})
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"
    assert "search request failed" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_signed_out_during_request() -> None:
    revoked = FakeSignal()
    revoked.abort()

    async def authorize(endpoint: str, signal: object = None) -> object:
        return SimpleAuthorization(
            kind="account",
            endpoint=endpoint,
            headers={"x-dsh-auth-token": "token"},
            revoked=revoked,
        )

    with pytest.raises(Exception) as raised:
        await provider(
            capture(RuntimeError("offline"))[0], apiKey=None, authorize=authorize
        ).search({"query": "q"})
    assert "account signed out" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_pre_dispatch_abort() -> None:
    post, calls = capture(response(search_blocks()))
    signal = FakeSignal()
    signal.abort()
    with pytest.raises(Exception) as raised:
        await provider(post).search({"query": "q"}, signal)
    assert getattr(raised.value, "code", None) == "WEB_ABORTED"
    assert calls == []


@pytest.mark.asyncio
async def test_unprocessable_body() -> None:
    bad = HttpResponse(200, None)
    with pytest.raises(Exception) as raised:
        await provider(capture(bad)[0]).search({"query": "q"})
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"
