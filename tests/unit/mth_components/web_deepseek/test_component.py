"""Probes for the opt-in component registration and credential resolution."""

from __future__ import annotations

import pytest
from magitech_harness.web import WebError

from mth_components.web_deepseek import component
from mth_components.web_deepseek.component import (
    DEFAULT_API_KEY_ENV,
    ApiKeySource,
    SimpleAuthorization,
    apply,
)

from .conftest import KeySource, capture, response


class FakeWeb:
    def __init__(self) -> None:
        self.search: list[object] = []
        self.fetch: list[object] = []

    def register_search_provider(self, provider: object) -> None:
        self.search.append(provider)

    def register_fetch_provider(self, provider: object) -> None:
        self.fetch.append(provider)


class FakeCtx:
    def __init__(self) -> None:
        self.web = FakeWeb()


class FakeAuth:
    def __init__(self, kind: str | None = None) -> None:
        self.requests: list[dict[str, object]] = []
        self.kind = kind

    def candidates(self, request: dict[str, object]) -> list[object]:
        self.requests.append(request)
        return [KeySource("https://api.deepseek.test/v1/tools/search", "account-key")]

    def route_kind(self, route: str | None) -> str | None:
        return self.kind

    async def authorize(
        self, request: dict[str, object], signal: object = None
    ) -> object:
        self.requests.append(request)
        return SimpleAuthorization(
            kind="account",
            endpoint="https://api.deepseek.com/anthropic/v1/messages",
            headers={"x-dsh-auth-token": "account-token"},
        )


def test_inject_declaration() -> None:
    assert apply.inject == ["web"]  # type: ignore[attr-defined]


def test_registers_three_providers(no_env: None) -> None:
    ctx = FakeCtx()
    apply(ctx, {"api_key": "literal"})
    assert [p.id for p in ctx.web.search] == [
        "deepseek-official",
        "deepseek-search-api",
    ]
    assert [p.id for p in ctx.web.fetch] == ["deepseek-fetch-api"]


@pytest.mark.asyncio
async def test_literal_and_environment_key(
    no_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = FakeCtx()
    apply(ctx, {"api_key": "literal"})
    native = ctx.web.search[0]
    assert native.available() is True

    monkeypatch.setenv(DEFAULT_API_KEY_ENV, "from-env")
    ctx = FakeCtx()
    apply(ctx)
    native = ctx.web.search[0]
    assert native.available() is True


@pytest.mark.asyncio
async def test_search_base_url_environment(
    no_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "DEEPSEEK_SEARCH_BASE_URL", "https://search.example/anthropic/v1"
    )
    ctx = FakeCtx()
    apply(ctx, {"api_key": "literal"})
    p = ctx.web.search[0]
    with pytest.raises(WebError):
        await p.search({"query": "q"})


@pytest.mark.asyncio
async def test_custom_capability_endpoints(
    no_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MY_SEARCH_KEY", "custom-key")
    post, _ = capture(response({"results": []}))
    ctx = FakeCtx()
    apply(
        ctx,
        {
            "api_key": "x",
            "http_post": post,
            "search_base_url": "https://custom.example/v1/tools",
            "search_api_key_env": "MY_SEARCH_KEY",
            "fetch_base_url": "https://fetch.example/v1/tools",
            "fetch_api_key_env": "MY_FETCH_KEY",
        },
    )
    native = ctx.web.search[0]
    assert native.available() is True

    search_api = ctx.web.search[1]
    options = search_api._resolve_options()
    assert options["guidance"].custom is True
    assert options["guidance"].base_url_field == "searchBaseURL"
    assert any(isinstance(source, ApiKeySource) for source in options["auth"].sources)
    assert await search_api.search({"query": "q"}) == {
        "sources": [],
        "truncated": False,
    }

    fetch_api = ctx.web.fetch[0]
    fetch_options = fetch_api._resolve_options()
    assert fetch_options["guidance"].subject == "Fetch"
    assert fetch_options["guidance"].custom is True


@pytest.mark.asyncio
async def test_account_auth_service(no_env: None) -> None:
    auth = FakeAuth()
    post, _ = capture(
        response({"content": [{"type": "web_search_tool_result", "content": []}]})
    )
    ctx = FakeCtx()
    apply(
        ctx,
        {
            "deepseek_auth": auth,
            "send_original_question": False,
            "http_post": post,
        },
    )
    native = ctx.web.search[0]
    native_options = native._resolve_options()
    assert native_options["authorize"] is not None
    assert native_options["apiKey"] is None
    assert await native.search({"query": "q"}) == {"sources": [], "truncated": False}
    assert auth.requests

    search_api = ctx.web.search[1]
    assert "originalQuestion" not in search_api._resolve_options()
    assert any(
        isinstance(source, KeySource)
        for source in search_api._resolve_options()["auth"].sources
    )
    assert await search_api.ready() is True


@pytest.mark.asyncio
async def test_api_key_source(no_env: None) -> None:
    source = ApiKeySource("https://api.deepseek.test/search", lambda: "k")
    assert await source.configured() is True
    authorization = await source.resolve()
    assert authorization is not None
    assert authorization.headers == {"authorization": "Bearer k"}
    empty = ApiKeySource("https://api.deepseek.test/search", lambda: None)
    assert await empty.configured() is False
    assert await empty.resolve() is None


@pytest.mark.asyncio
async def test_simple_authorization_callable() -> None:
    auth = SimpleAuthorization(kind="api-key", endpoint="https://x", headers={})
    assert await auth() is auth


def test_default_config_keys() -> None:
    assert DEFAULT_API_KEY_ENV == "DEEPSEEK_API_KEY"
    assert component.DEFAULT_CONFIG["count"] == 10
    assert component.DEFAULT_CONFIG["search_requests_per_second"] == 5
