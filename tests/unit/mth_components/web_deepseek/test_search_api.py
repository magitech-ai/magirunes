"""Behavioral equivalence for the DeepSeek Search API provider.

Expected bodies and messages are taken from the pinned reference
``packages/web/web-deepseek-api/tests/search.spec.ts``.
"""

from __future__ import annotations

import asyncio

import pytest

from mth_components.web_deepseek.component import SimpleAuthorization
from mth_components.web_deepseek.search_api import (
    DEEPSEEK_SEARCH_API_PROVIDER_ID,
    DeepSeekSearchApiProvider,
    bounded_question,
    map_search_response,
)
from mth_components.web_deepseek.transport import (
    DeepSeekWebAuth,
    DeepSeekWebGuidance,
    MisconfiguredSource,
)

from .conftest import AccountSource, FakeSignal, KeySource, capture, response

BASE = "https://api.deepseek.test/api/v1/tools"
GUIDANCE = DeepSeekWebGuidance(
    subject="Search",
    plugin="web-deepseek-api",
    custom=True,
    base_url_field="searchBaseURL",
    api_key_env_field="searchApiKeyEnv",
)


def search_response() -> dict[str, object]:
    return {
        "results": [
            {
                "rerank_score": 2.5,
                "title": "A",
                "url": "https://a.test",
                "snippet": "excerpt for A",
                "summary": "longer summary for A",
                "content": "",
                "site_name": "A News",
                "site_icon": "https://a.test/favicon.ico",
                "date": "2026-02-02T16:00:00+00:00",
                "authority": 4,
            },
            {
                "rerank_score": 1.2,
                "title": "B",
                "url": "https://b.test",
                "snippet": "",
                "summary": "",
                "content": "",
                "site_name": None,
                "site_icon": None,
                "date": None,
                "authority": -1,
            },
        ]
    }


def provider(
    sources: tuple[object, ...],
    *,
    count: int = 10,
    rps: int = 5,
    post: object = None,
    question: object = None,
    clock: object = None,
    sleep: object = None,
) -> DeepSeekSearchApiProvider:
    options = {
        "auth": DeepSeekWebAuth(sources=sources),
        "guidance": GUIDANCE,
        "count": count,
        "requestsPerSecond": rps,
        "http_post": post,
        "originalQuestion": (lambda: question) if question is not None else None,
    }
    return DeepSeekSearchApiProvider(lambda: options, clock=clock, sleep=sleep)


def test_id() -> None:
    assert DEEPSEEK_SEARCH_API_PROVIDER_ID == "deepseek-search-api"


def test_map_response_mirrors_reference() -> None:
    assert map_search_response(search_response()) == {
        "sources": [
            {
                "url": "https://a.test",
                "title": "A",
                "snippet": "excerpt for A",
                "summary": "longer summary for A",
                "publishedAt": "2026-02-02T16:00:00+00:00",
            },
            {"url": "https://b.test", "title": "B"},
        ],
        "truncated": False,
    }
    assert map_search_response({"results": []}) == {"sources": [], "truncated": False}
    assert map_search_response(
        {
            "results": [
                {"url": "https://a.test", "title": "", "snippet": "", "date": ""},
            ]
        }
    )["sources"] == [{"url": "https://a.test"}]


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"results": {}},
        {"results": [None]},
        {"results": [{"url": ""}]},
        {
            "results": [
                {"url": "https://a.test", "title": 1, "snippet": "", "date": None}
            ]
        },
        {
            "results": [
                {"url": "https://a.test", "title": "", "snippet": 1, "date": None}
            ]
        },
        {"results": [{"url": "https://a.test", "title": "", "snippet": "", "date": 1}]},
        {
            "results": [
                {
                    "url": "https://a.test",
                    "title": "",
                    "snippet": "",
                    "summary": 1,
                    "date": None,
                }
            ]
        },
    ],
)
def test_map_response_rejects_malformed(payload: object) -> None:
    with pytest.raises(Exception) as raised:
        map_search_response(payload)
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"


def test_availability() -> None:
    assert not provider(()).available()
    assert provider((KeySource(f"{BASE}/search", ""),)).available()
    assert provider((AccountSource(f"{BASE}/search", "t"),)).available()
    assert provider((MisconfiguredSource("route settings do not resolve"),)).available()
    assert not provider((KeySource(f"{BASE}/search", "k"),), count=0).available()
    assert not provider((KeySource(f"{BASE}/search", "k"),), count=1.5).available()  # type: ignore[arg-type]
    assert not provider((KeySource(f"{BASE}/search", "k"),), rps=0).available()
    assert not provider((KeySource(f"{BASE}/search", "k"),), rps=1.5).available()  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_ready_checks_presence_without_reading() -> None:
    key = KeySource(f"{BASE}/search", "ds-key")
    assert await provider((key,)).ready() is True
    assert key.resolve_calls == 0
    assert await provider((KeySource(f"{BASE}/search", None),)).ready() is False
    assert await provider((MisconfiguredSource("bad route"),)).ready() is False


@pytest.mark.parametrize(
    "max_results,expected",
    [
        (None, {"query": "hello", "count": 10, "need_content": False}),
        (5, {"query": "hello", "count": 5, "need_content": False}),
        (80, {"query": "hello", "count": 10, "need_content": False}),
    ],
)
@pytest.mark.asyncio
async def test_request_body(
    max_results: int | None, expected: dict[str, object]
) -> None:
    post, calls = capture(response(search_response()))
    source = KeySource(f"{BASE}/search", "ds-key")
    request: dict[str, object] = {"query": "hello"}
    if max_results is not None:
        request["maxResults"] = max_results
    result = await provider((source,), post=post).search(request)
    assert result["truncated"] is False
    assert calls[0]["url"] == f"{BASE}/search"
    assert calls[0]["body"] == expected
    assert calls[0]["headers"]["authorization"] == "Bearer ds-key"
    assert sorted(calls[0]["headers"]) == [
        "accept",
        "authorization",
        "content-type",
        "user-agent",
    ]


@pytest.mark.parametrize(
    "question,expected",
    [
        ("  How do\n\tI  install it?  ", "How do I install it?"),
        ("问" * 127 + "题题", "问" * 127 + "题"),
        ("a" * 127 + "😀😀", "a" * 127 + "😀"),
    ],
)
@pytest.mark.asyncio
async def test_original_question(question: str, expected: str) -> None:
    post, calls = capture(response(search_response()))
    await provider(
        (KeySource(f"{BASE}/search", "k"),), post=post, question=question
    ).search({"query": "q"})
    assert calls[0]["body"]["ori_question"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [None, "", " \n "])
async def test_no_original_question(question: str | None) -> None:
    post, calls = capture(response(search_response()))
    await provider(
        (KeySource(f"{BASE}/search", "k"),), post=post, question=question
    ).search({"query": "q"})
    assert "ori_question" not in calls[0]["body"]


def test_bounded_question_helper() -> None:
    assert bounded_question(None) is None
    assert bounded_question(" a  b ") == "a b"


@pytest.mark.asyncio
async def test_forwards_signal() -> None:
    post, calls = capture(response(search_response()))
    signal = FakeSignal()
    await provider((KeySource(f"{BASE}/search", "k"),), post=post).search(
        {"query": "q"}, signal
    )
    assert calls[0]["signal"] is signal


@pytest.mark.asyncio
async def test_pre_dispatch_abort() -> None:
    post, _ = capture(response(search_response()))
    signal = FakeSignal()
    signal.abort()
    with pytest.raises(Exception) as raised:
        await provider((KeySource(f"{BASE}/search", "k"),), post=post).search(
            {"query": "q"}, signal
        )
    assert getattr(raised.value, "code", None) == "WEB_ABORTED"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Sleeper:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)
        self.clock.now += round(seconds * 1000)


@pytest.mark.asyncio
async def test_rate_limit() -> None:
    clock = Clock()
    sleeper = Sleeper(clock)
    started: list[float] = []

    async def post(
        url: str, headers: dict[str, str], body: str, signal: object = None
    ) -> object:
        started.append(clock.now)
        return response(search_response())

    p = provider(
        (KeySource(f"{BASE}/search", "k"),),
        rps=2,
        post=post,
        clock=clock,
        sleep=sleeper,
    )
    await asyncio.gather(*(p.search({"query": q}) for q in "abcde"))
    assert started == [0, 0, 1001, 1001, 2002]


@pytest.mark.asyncio
async def test_wait_aborts() -> None:
    post, _ = capture(response(search_response()))
    p = provider((KeySource(f"{BASE}/search", "k"),), rps=1, post=post)
    await p.search({"query": "first"})
    signal = FakeSignal()
    waiting = p.search({"query": "second"}, signal)
    await asyncio.sleep(0)  # let the waiter register
    signal.abort(RuntimeError("stop"))
    with pytest.raises(Exception) as raised:
        await waiting
    assert getattr(raised.value, "code", None) == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_credential_missing() -> None:
    post, calls = capture(response(search_response()))
    p = provider((KeySource(f"{BASE}/search", None),), post=post)
    with pytest.raises(Exception) as raised:
        await p.search({"query": "q"})
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_CREDENTIAL_MISSING"
    assert calls == []


@pytest.mark.asyncio
async def test_registers_literal_authorization() -> None:
    post, calls = capture(response(search_response()))
    source = SimpleAuthorization(
        kind="api-key",
        endpoint=f"{BASE}/search",
        headers={"x-api-key": "literal"},
    )

    class LiteralSource:
        kind = "api-key"

        async def configured(self) -> bool:
            return True

        async def resolve(self, signal: object = None) -> object:
            return source

    await provider((LiteralSource(),), post=post).search({"query": "q"})
    assert calls[0]["headers"]["x-api-key"] == "literal"
