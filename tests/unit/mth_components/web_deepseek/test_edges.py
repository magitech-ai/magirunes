# ruff: noqa: E501
"""Edge branches of the DeepSeek Web providers, probed directly.

These cover cancellation, malformed payloads and failure containment that the
end-to-end provider probes reach only under rare interleavings.
"""

from __future__ import annotations

import asyncio

import pytest
from magitech_harness.web import WebError

from mth_components.web_deepseek import native_search, transport
from mth_components.web_deepseek.component import (
    DEFAULT_CONFIG,
    SimpleAuthorization,
    _missing_message,
    _native_auth_request,
    _sources,
)
from mth_components.web_deepseek.native_search import (
    DeepSeekSearchProvider,
    _dispatchable,
    citation_snippets,
    map_anthropic_response,
)
from mth_components.web_deepseek.search_api import DeepSeekSearchApiProvider
from mth_components.web_deepseek.transport import (
    DeepSeekWebAuth,
    DeepSeekWebGuidance,
    HttpResponse,
    WebRequest,
    _abortable,
    _credential_withdrawn_error,
    authorize,
    dispatch_deepseek_web,
    search_aborted,
    web_error,
)

from .conftest import AccountSource, FakeSignal, KeySource, capture, response
from .test_component import FakeAuth

GUIDANCE = DeepSeekWebGuidance(
    subject="Search",
    plugin="web-deepseek-api",
    custom=False,
    base_url_field="searchBaseURL",
    api_key_env_field="searchApiKeyEnv",
)


# --------------------------------------------------------------------------
# native_search
# --------------------------------------------------------------------------


def test_native_snippet_and_result_skips() -> None:
    assert citation_snippets([None, {"type": "text", "citations": None}]) == {}  # type: ignore[list-item]
    result = map_anthropic_response(
        {
            "content": [
                {
                    "type": "web_search_tool_result",
                    "content": [
                        None,
                        {"type": "other"},
                        {"type": "web_search_result", "url": ""},
                    ],
                },
            ]
        }
    )  # type: ignore[arg-type]
    assert result == {"sources": [], "truncated": False}


def test_dispatchable_value_error() -> None:
    assert _dispatchable("http://[bad-host") is False


def _native(post: object = None, **overrides: object) -> DeepSeekSearchProvider:
    options: dict[str, object] = {
        "apiKey": "k",
        "apiKeyEnv": "DEEPSEEK_API_KEY",
        "authorize": None,
        "baseURL": "https://api.deepseek.com/anthropic/v1",
        "model": "m",
        "apiVersion": "v",
        "maxTokens": 10,
        "maxUses": 1,
        "http_post": post,
        "recordRequest": None,
    }
    options.update(overrides)
    return DeepSeekSearchProvider(lambda: options)


@pytest.mark.asyncio
async def test_native_pre_auth_abort() -> None:
    async def authorize(endpoint: str, signal: object = None) -> object:
        return SimpleAuthorization("account", endpoint, {"x": "y"})

    signal = FakeSignal()
    signal.abort()
    with pytest.raises(WebError) as raised:
        await _native(authorize=authorize).search({"query": "q"}, signal)
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_native_authorize_wrapped_and_abort() -> None:
    async def web_failure(endpoint: str, signal: object = None) -> object:
        raise web_error("resolution failed", "WEB_PROVIDER_ERROR")

    async def aborted(endpoint: str, signal: object = None) -> object:
        raise search_aborted()

    with pytest.raises(WebError) as raised:
        await _native(apiKey=None, authorize=web_failure).search({"query": "q"})
    assert "credential resolution failed" in raised.value.message

    with pytest.raises(WebError) as raised:
        await _native(apiKey=None, authorize=aborted).search({"query": "q"})
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_native_abort_between_auth_and_body() -> None:
    signal = FakeSignal()

    async def authorize(endpoint: str, s: object = None) -> object:
        signal.abort()
        return SimpleAuthorization("account", endpoint, {"x": "y"})

    with pytest.raises(WebError) as raised:
        await _native(apiKey=None, authorize=authorize).search({"query": "q"}, signal)
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_native_abort_after_record() -> None:
    signal = FakeSignal()

    def record(request: object) -> None:
        signal.abort()

    with pytest.raises(WebError) as raised:
        await _native(recordRequest=record).search({"query": "q"}, signal)
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_native_interrupted_abort_and_cancel() -> None:
    signal = FakeSignal()

    async def aborting_post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        signal.abort()
        raise RuntimeError("offline")

    with pytest.raises(WebError) as raised:
        await _native(post=aborting_post).search({"query": "q"}, signal)
    assert raised.value.code == "WEB_ABORTED"

    async def cancelling_post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        raise asyncio.CancelledError()

    with pytest.raises(WebError) as raised:
        await _native(post=cancelling_post).search({"query": "q"})
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_native_post_web_error_reraised() -> None:
    async def failing_post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        raise web_error("boom", "WEB_CUSTOM")

    with pytest.raises(WebError) as raised:
        await _native(post=failing_post).search({"query": "q"})
    assert raised.value.code == "WEB_CUSTOM"


@pytest.mark.asyncio
async def test_native_http_message_fallback() -> None:
    post, _ = capture(response({"error": 7, "message": "fallback detail"}, 400))
    with pytest.raises(WebError) as raised:
        await _native(post=post).search({"query": "q"})
    assert "fallback detail" in raised.value.message


class UnreadableResponse:
    status_code = 400

    def json(self) -> object:
        raise RuntimeError("unreadable body")


@pytest.mark.asyncio
async def test_native_error_body_read_aborted() -> None:
    signal = FakeSignal()

    async def post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        signal.abort()
        return UnreadableResponse()  # type: ignore[return-value]

    with pytest.raises(WebError) as raised:
        await _native(post=post).search({"query": "q"}, signal)
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_native_reject_failure_keeps_http_error() -> None:
    async def authorize(endpoint: str, signal: object = None) -> object:
        async def reject() -> None:
            raise RuntimeError("storage failed")

        return SimpleAuthorization("account", endpoint, {"x": "y"}, reject=reject)

    post, _ = capture(response({"error": "bad"}, 401))
    with pytest.raises(WebError) as raised:
        await _native(post=post, apiKey=None, authorize=authorize).search(
            {"query": "q"}
        )
    assert "HTTP 401" in raised.value.message


@pytest.mark.asyncio
async def test_native_aborted_error_body_raises_aborted() -> None:
    signal = FakeSignal()

    async def post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        signal.abort()
        return UnreadableResponse()  # type: ignore[return-value]

    with pytest.raises(WebError) as raised:
        await _native(post=post).search({"query": "q"}, signal)
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_native_success_aborted_and_decode_failures() -> None:
    blocks = {"content": [{"type": "web_search_tool_result", "content": []}]}
    signal = FakeSignal()

    async def aborting_post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        signal.abort()
        return response(blocks)

    with pytest.raises(WebError) as raised:
        await _native(post=aborting_post).search({"query": "q"}, signal)
    assert raised.value.code == "WEB_ABORTED"

    def failing_decode(payload: object) -> object:
        raise invalid()

    monkeypatched = native_search.map_anthropic_response
    native_search.map_anthropic_response = failing_decode  # type: ignore[assignment]
    try:
        with pytest.raises(WebError) as raised:
            await _native(post=capture(response(blocks))[0]).search({"query": "q"})
        assert raised.value.code == "WEB_PROVIDER_ERROR"
    finally:
        native_search.map_anthropic_response = monkeypatched  # type: ignore[assignment]

    def runtime_decode(payload: object) -> object:
        raise RuntimeError("bad shape")

    native_search.map_anthropic_response = runtime_decode  # type: ignore[assignment]
    try:
        with pytest.raises(WebError) as raised:
            await _native(post=capture(response(blocks))[0]).search({"query": "q"})
        assert "unprocessable response body" in raised.value.message
    finally:
        native_search.map_anthropic_response = monkeypatched  # type: ignore[assignment]


def invalid() -> WebError:
    return WebError("decode failed", "WEB_PROVIDER_ERROR")


# --------------------------------------------------------------------------
# search_api
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wait_slot_pre_abort() -> None:
    p = DeepSeekSearchApiProvider(lambda: {})
    signal = FakeSignal()
    signal.abort()
    with pytest.raises(WebError) as raised:
        await p._wait_for_slot(1, signal)
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_abortable_delay_with_signal() -> None:
    p = DeepSeekSearchApiProvider(lambda: {})
    signal = FakeSignal()

    async def sleep(seconds: float) -> None:
        await asyncio.sleep(0.01)

    async def abort_soon() -> None:
        await asyncio.sleep(0)
        signal.abort()

    with pytest.raises(WebError) as raised:
        await asyncio.gather(p._abortable_delay(10, signal), abort_soon())
    assert raised.value.code == "WEB_ABORTED"

    await p._abortable_delay(0, FakeSignal())


@pytest.mark.asyncio
async def test_abort_wait_direct() -> None:
    signal = FakeSignal()
    signal.abort()
    await DeepSeekSearchApiProvider._abort_wait(signal)

    later = FakeSignal()
    task = asyncio.ensure_future(DeepSeekSearchApiProvider._abort_wait(later))
    await asyncio.sleep(0)
    later.abort()
    await task


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------


class FakeClient:
    def __init__(
        self, status: int, json_value: object, raise_json: bool = False
    ) -> None:
        self.status = status
        self.json_value = json_value
        self.raise_json = raise_json

    async def __aenter__(self) -> FakeClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def post(self, url: str, headers: dict[str, str], content: str) -> FakeClient:
        return self

    @property
    def status_code(self) -> int:
        return self.status

    def json(self) -> object:
        if self.raise_json:
            raise ValueError("not json")
        return self.json_value


@pytest.mark.asyncio
async def test_default_http_post_edges(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        transport.httpx, "AsyncClient", lambda **kw: FakeClient(302, {})
    )
    with pytest.raises(RuntimeError, match="redirect"):
        await transport.default_http_post("https://x", {}, "{}")

    monkeypatch.setattr(
        transport.httpx,
        "AsyncClient",
        lambda **kw: FakeClient(200, None, raise_json=True),
    )
    result = await transport.default_http_post("https://x", {}, "{}")
    assert result.payload is None


@pytest.mark.asyncio
async def test_abortable_direct() -> None:
    async def failing() -> object:
        raise RuntimeError("later failure")

    signal = FakeSignal()
    signal.abort()
    with pytest.raises(WebError) as raised:
        await _abortable(failing(), signal)
    assert raised.value.code == "WEB_ABORTED"

    async def slow() -> object:
        await asyncio.sleep(10)
        return None

    signal2 = FakeSignal()

    async def abort_soon() -> None:
        await asyncio.sleep(0)
        signal2.abort()

    with pytest.raises(WebError) as raised:
        await asyncio.gather(_abortable(slow(), signal2), abort_soon())
    assert raised.value.code == "WEB_ABORTED"


def test_withdrawn_api_key_message() -> None:
    error = _credential_withdrawn_error("api-key", None)
    assert "check that credential on the Models page" in error.message


@pytest.mark.asyncio
async def test_authorize_loop_abort_and_web_error() -> None:
    signal = FakeSignal()

    class AbortingSource:
        kind = "api-key"

        async def configured(self) -> bool:
            return True

        async def resolve(self, s: object = None) -> object:
            signal.abort()
            return None

    with pytest.raises(WebError) as raised:
        await authorize(
            DeepSeekWebAuth(sources=(AbortingSource(), KeySource("https://x", "k"))),
            signal,
        )  # type: ignore[arg-type]
    assert raised.value.code == "WEB_ABORTED"

    class AbortWebErrorSource:
        kind = "api-key"

        async def configured(self) -> bool:
            return True

        async def resolve(self, s: object = None) -> object:
            raise search_aborted()

    with pytest.raises(WebError) as raised:
        await authorize(DeepSeekWebAuth(sources=(AbortWebErrorSource(),)), None)  # type: ignore[arg-type]
    assert raised.value.code == "WEB_ABORTED"

    class WebErrorSource:
        kind = "api-key"

        async def configured(self) -> bool:
            return True

        async def resolve(self, s: object = None) -> object:
            raise web_error("malformed key", "WEB_PROVIDER_MISCONFIGURED")

    with pytest.raises(WebError) as raised:
        await authorize(DeepSeekWebAuth(sources=(WebErrorSource(),)), None)  # type: ignore[arg-type]
    assert raised.value.code == "WEB_PROVIDER_ERROR"
    assert "malformed key" in raised.value.message


@pytest.mark.asyncio
async def test_dispatch_interrupted_branches() -> None:
    signal = FakeSignal()

    async def aborting_post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        signal.abort()
        raise RuntimeError("offline")

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(
                body={}, decode=lambda v: v, guidance=GUIDANCE, http_post=aborting_post
            ),
            signal,
        )
    assert raised.value.code == "WEB_ABORTED"

    def aborting_decode(value: object) -> object:
        signal.abort()
        raise RuntimeError("bad")

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(
                body={},
                decode=aborting_decode,
                guidance=GUIDANCE,
                http_post=capture(response({}))[0],
            ),
            signal,
        )
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_dispatch_post_web_error_reraised() -> None:
    async def failing_post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        raise web_error("custom", "WEB_CUSTOM")

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(
                body={}, decode=lambda v: v, guidance=GUIDANCE, http_post=failing_post
            ),
        )
    assert raised.value.code == "WEB_CUSTOM"


@pytest.mark.asyncio
async def test_dispatch_http_message_fallback() -> None:
    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(
                body={},
                decode=lambda v: v,
                guidance=GUIDANCE,
                http_post=capture(response({"error": 3, "message": "plain"}, 500))[0],
            ),
        )
    assert "plain" in raised.value.message


@pytest.mark.asyncio
async def test_dispatch_error_body_read_aborted() -> None:
    signal = FakeSignal()

    async def post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        signal.abort()
        return UnreadableResponse()  # type: ignore[return-value]

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(body={}, decode=lambda v: v, guidance=GUIDANCE, http_post=post),
            signal,
        )
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_dispatch_success_aborted_and_decode_failures() -> None:
    signal = FakeSignal()

    async def post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        signal.abort()
        return response({})

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(body={}, decode=lambda v: v, guidance=GUIDANCE, http_post=post),
            signal,
        )
    assert raised.value.code == "WEB_ABORTED"

    def failing_decode(value: object) -> object:
        raise WebError("decode failed", "WEB_PROVIDER_ERROR")

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(
                body={},
                decode=failing_decode,
                guidance=GUIDANCE,
                http_post=capture(response({}))[0],
            ),
        )
    assert raised.value.message.startswith("decode failed")


def test_citation_non_dict_citation() -> None:
    assert citation_snippets([{"type": "text", "citations": [None]}]) == {}  # type: ignore[list-item]


@pytest.mark.asyncio
async def test_native_decode_abort_and_error_shapes() -> None:
    signal = FakeSignal()

    def decode(value: object) -> object:
        signal.abort()
        raise RuntimeError("bad")

    post, _ = capture(response({"content": []}))
    provider = _native(post=post)
    monkeypatched = native_search.map_anthropic_response
    native_search.map_anthropic_response = decode  # type: ignore[assignment]
    try:
        with pytest.raises(WebError) as raised:
            await provider.search({"query": "q"}, signal)
        assert raised.value.code == "WEB_ABORTED"
    finally:
        native_search.map_anthropic_response = monkeypatched  # type: ignore[assignment]

    for payload in ([], "bad", {"error": 7}):
        post, _ = capture(response(payload, 503))
        with pytest.raises(WebError) as raised:
            await _native(post=post).search({"query": "q"})
        assert "HTTP 503" in raised.value.message

    async def authorize(endpoint: str, s: object = None) -> object:
        return SimpleAuthorization("account", endpoint, {"x": "y"})

    post, _ = capture(response({"error": "bad"}, 401))
    with pytest.raises(WebError) as raised:
        await _native(post=post, apiKey=None, authorize=authorize).search(
            {"query": "q"}
        )
    assert "rejected the account sign-in" in raised.value.message


@pytest.mark.asyncio
async def test_transport_withdrawn_account_and_cancel() -> None:
    source = AccountSource("https://x", "t")
    revoked = FakeSignal()
    revoked.abort()
    source.revoked = revoked
    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(source,)),  # type: ignore[arg-type]
            WebRequest(
                body={},
                decode=lambda v: v,
                guidance=GUIDANCE,
                http_post=capture(RuntimeError("offline"))[0],
            ),
        )
    assert "account signed out" in raised.value.message

    async def cancelling_post(
        url: str, headers: dict[str, str], body: str, s: object = None
    ) -> HttpResponse:
        raise asyncio.CancelledError()

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(
                body={},
                decode=lambda v: v,
                guidance=GUIDANCE,
                http_post=cancelling_post,
            ),
        )
    assert raised.value.code == "WEB_ABORTED"

    def runtime_decode(value: object) -> object:
        raise RuntimeError("bad")

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(
                body={},
                decode=runtime_decode,
                guidance=GUIDANCE,
                http_post=capture(response({}))[0],
            ),
        )
    assert "unprocessable response body" in raised.value.message


def test_web_error_non_exception_cause() -> None:
    assert web_error("m", "c", "not an exception").cause == "not an exception"


@pytest.mark.asyncio
async def test_sources_only_api_key_env(
    monkeypatch: pytest.MonkeyPatch, no_env: None
) -> None:
    monkeypatch.setenv("ONLY_REF", "ref-key")
    state = {
        **DEFAULT_CONFIG,
        "api_key_env": "ONLY_REF",
        "search_api_key_env": "ONLY_REF",
    }
    auth, custom = _sources(state, "https://x/search", "/search", "auto", "search")
    assert custom is True
    assert await auth.sources[0].configured() is True  # type: ignore[union-attr]


def test_native_no_snippet_source() -> None:
    result = map_anthropic_response(
        {
            "content": [
                {
                    "type": "web_search_tool_result",
                    "content": [
                        {"type": "web_search_result", "url": "https://c.test"},
                    ],
                },
            ]
        }
    )  # type: ignore[arg-type]
    assert result["sources"] == [{"url": "https://c.test"}]


@pytest.mark.asyncio
async def test_transport_decode_cancel() -> None:
    def decode(value: object) -> object:
        raise asyncio.CancelledError()

    with pytest.raises(WebError) as raised:
        await dispatch_deepseek_web(
            DeepSeekWebAuth(sources=(KeySource("https://x", "k"),)),  # type: ignore[arg-type]
            WebRequest(
                body={},
                decode=decode,
                guidance=GUIDANCE,
                http_post=capture(response({}))[0],
            ),
        )
    assert raised.value.code == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_sources_only_base_url(no_env: None) -> None:
    state = {**DEFAULT_CONFIG, "search_base_url": "https://own.example/v1/tools"}
    auth, custom = _sources(state, "https://x/search", "/search", "auto", "search")
    assert custom is True
    assert await auth.sources[0].configured() is False  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_sources_default_no_auth_service(no_env: None) -> None:
    auth, custom = _sources(
        DEFAULT_CONFIG, "https://x/search", "/search", "auto", "search"
    )
    assert custom is False
    assert len(auth.sources) == 1
    assert await auth.sources[0].configured() is False  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_default_http_post_signal_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        transport.httpx, "AsyncClient", lambda **kw: FakeClient(200, {"a": 1})
    )
    signal = FakeSignal()
    result = await transport.default_http_post("https://x", {}, "{}", signal)
    assert result.status_code == 200

    class BlockingClient(FakeClient):
        async def post(self, url: str, headers: dict[str, str], content: str) -> object:
            await asyncio.sleep(10)
            return self

    monkeypatch.setattr(
        transport.httpx, "AsyncClient", lambda **kw: BlockingClient(200, {})
    )
    signal2 = FakeSignal()
    task = asyncio.ensure_future(
        transport.default_http_post("https://x", {}, "{}", signal2)
    )
    await asyncio.sleep(0)
    signal2.abort()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_composed_signal_paths() -> None:
    signal = FakeSignal()
    revoked = FakeSignal()
    composed = transport.compose_signal(signal, revoked)
    assert composed.aborted is False
    seen: list[bool] = []
    remove = composed.on_abort(lambda: seen.append(True))
    signal.abort("stop")
    assert composed.aborted is True
    assert composed.reason == "stop"
    assert seen == [True]
    signal.abort("again")
    assert seen == [True]
    remove()
    remove()
    assert composed.on_abort(lambda: None)() is None

    no_revoked = transport.ComposedSignal(FakeSignal(), None)
    assert no_revoked.aborted is False

    already = FakeSignal()
    already.abort()
    composed2 = transport.compose_signal(already, FakeSignal())
    assert composed2.aborted is True

    revoked_only = FakeSignal()
    revoked_only.abort()
    composed3 = transport.compose_signal(None, revoked_only)
    assert composed3.aborted is True

    plain = FakeSignal()
    assert transport.compose_signal(plain, None) is plain


@pytest.mark.asyncio
async def test_rule_specific_missing_messages() -> None:
    expected = {
        "account-conversation": "uses the DeepSeek account sign-in of this conversation",
        "official-conversation": "uses the DeepSeek API key, as this conversation's model provider does",
        "other-conversation": "uses the DeepSeek API key, then the DeepSeek account sign-in",
        "account": "bills only the signed-in DeepSeek account",
        "api-key": "bills only the DeepSeek API key",
    }
    for rule, fragment in expected.items():
        message = _missing_message("search", rule, "MY_KEY")
        assert fragment in message
        if rule != "account":
            assert '"MY_KEY"' in message
        assert "Only the user" not in message
    assert "bills only the DeepSeek API key" in _missing_message(
        "fetch", "api-key", "K"
    )


@pytest.mark.asyncio
async def test_custom_candidates_and_native_rules(no_env: None) -> None:
    class Candidates(FakeAuth):
        def route_kind(self, route: str | None) -> str | None:
            return "account" if route == "deepseek-account" else None

        def candidates(self, request: dict[str, object]) -> list[object]:
            self.requests.append(request)
            return [
                {"unresolved": "deployment", "kind": "api-key"},
                KeySource("https://x", "k"),
            ]

    service = Candidates()
    state = {
        **DEFAULT_CONFIG,
        "api_key": "literal",
        "deepseek_auth": service,
        "search_base_url": "https://own/v1/tools",
    }
    auth, custom = _sources(
        state,
        "https://own/v1/tools/search",
        "/search",
        "api-key",
        "search",
        "deepseek-account",
    )
    assert custom is True
    assert len(auth.sources) == 1
    request = service.requests[0]
    assert request["accepts"] == ["api-key"]
    assert request["connections"]["api-key"]["reference"] == "DEEPSEEK_API_KEY"

    assert (
        _native_auth_request(
            {**state, "deepseek_auth": None}, None, "https://x/messages"
        )
        is None
    )
    official = _native_auth_request(state, "deepseek-official", "https://x/messages")
    assert official is None
    state2 = {**state, "api_key": None}
    account = _native_auth_request(state2, "deepseek-account", "https://x/messages")
    assert account is not None
    assert account["accepts"] == ["account", "api-key"]
    assert account["billing"] == "auto"
