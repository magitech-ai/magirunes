"""Behavioral equivalence for the shared DeepSeek web transport.

Credential ordering, readiness and error codes follow the pinned reference
``packages/web/web-deepseek-api/tests/transport.spec.ts``.
"""

from __future__ import annotations

import pytest

from mth_components.web_deepseek.transport import (
    DeepSeekWebAuth,
    DeepSeekWebGuidance,
    MisconfiguredSource,
    WebRequest,
    authorize,
    dispatch_deepseek_web,
    has_deepseek_web_credential,
    invalid_response,
    is_deepseek_web_auth_ready,
    is_record,
    search_aborted,
    web_error,
)

from .conftest import AccountSource, FakeSignal, KeySource, capture, response

API = "https://api.deepseek.test/v1/tools"
ACCOUNT = "https://account.deepseek.test/v1/tools"
GUIDANCE = DeepSeekWebGuidance(
    subject="Search",
    plugin="web-deepseek-api",
    custom=False,
    base_url_field="searchBaseURL",
    api_key_env_field="searchApiKeyEnv",
)


def auth(
    *sources: object, message: str = "no credential for this search"
) -> DeepSeekWebAuth:
    return DeepSeekWebAuth(sources=sources, missing_credential_message=message)  # type: ignore[arg-type]


def dispatch(
    sources: tuple[object, ...],
    post: object,
    *,
    signal: object = None,
    message: str = "no credential for this search",
    record: object = None,
    wait: object = None,
) -> object:
    async def no_wait(s: object) -> None:
        return None

    return dispatch_deepseek_web(
        DeepSeekWebAuth(sources=sources, missing_credential_message=message),  # type: ignore[arg-type]
        WebRequest(
            body={"query": "q"},
            decode=lambda value: value,
            guidance=GUIDANCE,
            http_post=post,
            record_request=record,
            wait_to_send=wait or no_wait,
        ),
        signal,
    )


def test_helpers() -> None:
    assert is_record({}) is True
    assert is_record([]) is False
    assert invalid_response().code == "WEB_PROVIDER_ERROR"
    assert search_aborted().code == "WEB_ABORTED"
    assert web_error("m", "c", RuntimeError("cause")).cause is not None
    assert not has_deepseek_web_credential(auth())
    assert has_deepseek_web_credential(auth(KeySource(f"{API}/search", "k")))


@pytest.mark.asyncio
async def test_account_first_sends_only_account_token() -> None:
    post, calls = capture(response({}))
    account = AccountSource(f"{ACCOUNT}/search", "account-token")
    key = KeySource(f"{API}/search", "resolved-key")
    await dispatch((account, key), post)
    assert len(calls) == 1
    assert calls[0]["url"] == f"{ACCOUNT}/search"
    assert calls[0]["headers"]["x-dsh-auth-token"] == "account-token"
    assert "authorization" not in calls[0]["headers"]
    assert key.resolve_calls == 0


@pytest.mark.asyncio
async def test_key_first_sends_only_key() -> None:
    post, calls = capture(response({}))
    key = KeySource(f"{API}/search", "resolved-key")
    account = AccountSource(f"{ACCOUNT}/search", "account-token")
    await dispatch((key, account), post)
    assert calls[0]["url"] == f"{API}/search"
    assert calls[0]["headers"]["authorization"] == "Bearer resolved-key"
    assert "x-dsh-auth-token" not in calls[0]["headers"]
    assert key.configured_calls == 0
    assert await account.configured() is True


@pytest.mark.asyncio
async def test_absent_key_falls_to_account() -> None:
    post, calls = capture(response({}))
    await dispatch(
        (KeySource(f"{API}/search", None), AccountSource(f"{ACCOUNT}/search", "t")),
        post,
    )
    assert calls[0]["headers"]["x-dsh-auth-token"] == "t"


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, ""])
async def test_absent_account_falls_to_key(token: str | None) -> None:
    post, calls = capture(response({}))
    await dispatch(
        (AccountSource(f"{ACCOUNT}/search", token), KeySource(f"{API}/search", "k")),
        post,
    )
    assert calls[0]["headers"]["authorization"] == "Bearer k"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sources",
    [
        (),
        (KeySource(f"{API}/search", None), AccountSource(f"{ACCOUNT}/search", None)),
    ],
)
async def test_no_credential_reports_diagnostic(sources: tuple[object, ...]) -> None:
    post, calls = capture(response({}))
    with pytest.raises(Exception) as raised:
        await dispatch(sources, post)
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_CREDENTIAL_MISSING"
    assert getattr(raised.value, "message", None) == "no credential for this search"
    assert calls == []


@pytest.mark.asyncio
async def test_default_missing_message() -> None:
    with pytest.raises(Exception) as raised:
        await dispatch(
            (),
            capture(response({}))[0],
            message="DeepSeek web access has no credential to send",
        )
    assert (
        getattr(raised.value, "message", None)
        == "DeepSeek web access has no credential to send"
    )


@pytest.mark.asyncio
async def test_earlier_source_skips_misconfigured() -> None:
    post, calls = capture(response({}))
    await dispatch(
        (AccountSource(f"{ACCOUNT}/search", "t"), MisconfiguredSource("bad")), post
    )
    assert calls[0]["url"] == f"{ACCOUNT}/search"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sources",
    [
        (
            MisconfiguredSource("route settings do not resolve"),
            KeySource(f"{API}/search", "k"),
        ),
        (
            AccountSource(f"{ACCOUNT}/search", None),
            MisconfiguredSource("route settings do not resolve"),
        ),
    ],
)
async def test_misconfigured_source_fails(sources: tuple[object, ...]) -> None:
    post, calls = capture(response({}))
    with pytest.raises(Exception) as raised:
        await dispatch(sources, post)
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_MISCONFIGURED"
    assert getattr(raised.value, "message", None) == "route settings do not resolve"
    assert calls == []


@pytest.mark.asyncio
async def test_read_failure_stops_operation() -> None:
    post, calls = capture(response({}))
    failing = AccountSource(
        f"{ACCOUNT}/search", "t", fail=RuntimeError("account storage failed")
    )
    later = KeySource(f"{API}/search", "k")
    with pytest.raises(Exception) as raised:
        await dispatch((failing, later), post)
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"
    assert "account storage failed" in getattr(raised.value, "message", "")
    assert later.resolve_calls == 0
    assert calls == []


@pytest.mark.asyncio
async def test_read_abortable_failure() -> None:
    post, _ = capture(response({}))
    signal = FakeSignal()
    signal.abort()
    with pytest.raises(Exception) as raised:
        await dispatch((KeySource(f"{API}/search", "k"),), post, signal=signal)
    assert getattr(raised.value, "code", None) == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_authorize_direct() -> None:
    result = await authorize(auth(KeySource(f"{API}/search", "k")), None)
    assert result.headers == {"authorization": "Bearer k"}


@pytest.mark.asyncio
async def test_readiness() -> None:
    key = KeySource(f"{API}/search", "k")
    assert await is_deepseek_web_auth_ready(auth(key)) is True
    assert key.resolve_calls == 0
    assert (
        await is_deepseek_web_auth_ready(auth(KeySource(f"{API}/search", None)))
        is False
    )
    assert await is_deepseek_web_auth_ready(auth(MisconfiguredSource("bad"))) is False
    assert (
        await is_deepseek_web_auth_ready(auth(AccountSource(f"{ACCOUNT}/search", None)))
        is False
    )
    assert (
        await is_deepseek_web_auth_ready(
            auth(
                AccountSource(f"{ACCOUNT}/search", ""),
                KeySource(f"{API}/search", None),
            )
        )
        is False
    )
    unreadable = AccountSource(
        f"{ACCOUNT}/search", "t", fail=RuntimeError("grant unreadable")
    )
    later = KeySource(f"{API}/search", "k")
    assert await is_deepseek_web_auth_ready(auth(unreadable, later)) is False
    assert later.configured_calls == 0


@pytest.mark.asyncio
async def test_account_401_rejection() -> None:
    post, _ = capture(response({"error": {"message": "invalid token"}}, 401))
    account = AccountSource(f"{ACCOUNT}/search", "t")
    with pytest.raises(Exception) as raised:
        await dispatch((account,), post)
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"
    assert "rejected the account sign-in" in getattr(raised.value, "message", "")
    assert account.rejected == ["t"]


@pytest.mark.asyncio
async def test_account_401_reject_failure_keeps_http_error() -> None:
    post, _ = capture(response({"error": "invalid token"}, 401))
    account = AccountSource(f"{ACCOUNT}/search", "t")

    async def failing_reject() -> None:
        account.rejected.append("t")
        raise RuntimeError("storage failed")

    authorization = await account.resolve()
    object.__setattr__(authorization, "reject", failing_reject)

    class Source:
        kind = "account"

        async def configured(self) -> bool:
            return True

        async def resolve(self, signal: object = None) -> object:
            return authorization

    with pytest.raises(Exception) as raised:
        await dispatch((Source(),), post)
    assert "HTTP 401" in getattr(raised.value, "message", "")
    assert account.rejected == ["t"]


@pytest.mark.asyncio
async def test_api_key_401_keeps_endpoint_guidance() -> None:
    post, _ = capture(response({"error": "bad"}, 401))
    with pytest.raises(Exception) as raised:
        await dispatch((KeySource(f"{API}/search", "k"),), post)
    assert "derives this endpoint" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_http_error_with_non_object_detail() -> None:
    post, _ = capture(response({"error": "plain", "message": "other"}, 500))
    with pytest.raises(Exception) as raised:
        await dispatch((KeySource(f"{API}/search", "k"),), post)
    assert "HTTP 500): plain" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_http_error_with_no_detail() -> None:
    post, _ = capture(response([], 503))
    with pytest.raises(Exception) as raised:
        await dispatch((KeySource(f"{API}/search", "k"),), post)
    assert getattr(raised.value, "message", "").startswith(
        "DeepSeek API error (HTTP 503)"
    )


@pytest.mark.asyncio
async def test_body_read_failure_keeps_status() -> None:
    post = capture(response({}))[0]

    class Unreadable:
        status_code = 502

        def json(self) -> object:
            raise RuntimeError("body read failed")

    async def post_unreadable(
        url: str, headers: dict[str, str], body: str, signal: object = None
    ) -> object:
        return Unreadable()

    del post
    with pytest.raises(Exception) as raised:
        await dispatch((KeySource(f"{API}/search", "k"),), post_unreadable)
    assert "HTTP 502" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_redirect_fails() -> None:
    post, _ = capture(response(None, 302))
    with pytest.raises(Exception) as raised:
        await dispatch((KeySource(f"{API}/search", "k"),), post)
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"
    assert "redirect" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_network_failure() -> None:
    with pytest.raises(Exception) as raised:
        await dispatch(
            (KeySource(f"{API}/search", "k"),), capture(RuntimeError("offline"))[0]
        )
    assert "web request failed" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_malformed_success_body() -> None:
    def decode(value: object) -> object:
        raise RuntimeError("bad payload")

    with pytest.raises(Exception) as raised:
        await dispatch_deepseek_web(
            auth(KeySource(f"{API}/search", "k")),
            WebRequest(
                body={},
                decode=decode,
                guidance=GUIDANCE,
                http_post=capture(response({}))[0],
            ),
        )
    assert getattr(raised.value, "code", None) == "WEB_PROVIDER_ERROR"
    assert "unprocessable response body" in getattr(raised.value, "message", "")


@pytest.mark.asyncio
async def test_record_request_and_wait() -> None:
    post, calls = capture(response({}))
    recorded: list[str] = []
    waited: list[object] = []

    async def wait(signal: object) -> None:
        waited.append(signal)

    result = await dispatch(
        (KeySource(f"{API}/search", "k"),),
        post,
        record=recorded.append,
        wait=wait,
    )
    assert result == {}
    assert recorded == [f"{API}/search"]
    assert waited == [None]
    assert calls[0]["body"] == {"query": "q"}


@pytest.mark.asyncio
async def test_wait_abort() -> None:
    signal = FakeSignal()

    async def wait(s: object) -> None:
        signal.abort()

    with pytest.raises(Exception) as raised:
        await dispatch(
            (KeySource(f"{API}/search", "k"),),
            capture(response({}))[0],
            signal=signal,
            wait=wait,
        )
    assert getattr(raised.value, "code", None) == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_record_abort() -> None:
    signal = FakeSignal()

    def record(endpoint: str) -> None:
        signal.abort()

    with pytest.raises(Exception) as raised:
        await dispatch(
            (KeySource(f"{API}/search", "k"),),
            capture(response({}))[0],
            signal=signal,
            record=record,
        )
    assert getattr(raised.value, "code", None) == "WEB_ABORTED"


@pytest.mark.asyncio
async def test_credential_withdrawn() -> None:
    source = KeySource(f"{API}/search", "k")
    revoked = FakeSignal()
    revoked.abort()
    source.revoked = revoked
    with pytest.raises(Exception) as raised:
        await dispatch((source,), capture(RuntimeError("offline"))[0])
    assert "credential this web request carried was withdrawn" in getattr(
        raised.value, "message", ""
    )


@pytest.mark.asyncio
async def test_decode_web_error_keeps_message() -> None:
    def decode(value: object) -> object:
        raise invalid_response()

    with pytest.raises(Exception) as raised:
        await dispatch_deepseek_web(
            auth(KeySource(f"{API}/search", "k")),
            WebRequest(
                body={},
                decode=decode,
                guidance=GUIDANCE,
                http_post=capture(response({}))[0],
            ),
        )
    assert getattr(raised.value, "message", "").startswith(
        "DeepSeek returned an invalid response body"
    )
