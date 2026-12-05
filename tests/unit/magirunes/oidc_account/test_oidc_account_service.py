"""Probes for the opt-in OIDC account provider (issue #168)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from animas import Context
from magimoire.credentials import CredentialService

from magirunes.credentials_local.component import apply as apply_credentials_local
from magirunes.oidc_account import OidcAccountError
from magirunes.oidc_account.component import apply
from magirunes.oidc_account.service import OidcAccountService

ISSUER = "https://premium-grouse-9000.clerk.accounts.dev"
DISCOVERY = {
    "issuer": ISSUER,
    "authorization_endpoint": f"{ISSUER}/oauth/authorize",
    "token_endpoint": f"{ISSUER}/oauth/token",
    "userinfo_endpoint": f"{ISSUER}/oauth/userinfo",
    "jwks_uri": f"{ISSUER}/.well-known/jwks.json",
}
USERINFO = {
    "sub": "user_123",
    "email": "jev@intelligence.ai",
    "name": "Jev",
    "email_verified": True,
}
TOKENS = {"access_token": "access-1", "refresh_token": "refresh-1"}
VIEW = {
    "sub": "user_123",
    "email": "jev@intelligence.ai",
    "name": "Jev",
    "emailVerified": True,
}


class _Credentials:
    """Minimal credentials seam with the engine's read/modify/delete shape."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.records: dict[str, dict[str, Any]] = {}

    def read_record(self, key: str) -> dict[str, Any] | None:
        return self.records.get(key)

    def modify_record(self, key: str, mutation: Any) -> None:
        updated = mutation(self.records.get(key))
        if updated is None:
            self.records.pop(key, None)
        else:
            self.records[key] = dict(updated)
        self.ctx.emit("credentials/record-updated", key)

    def delete_record(self, key: str) -> None:
        self.records.pop(key, None)


class _Transport(httpx.BaseTransport):
    def __init__(self) -> None:
        self.discovery = dict(DISCOVERY)
        self.token_status = 200
        self.token_payload: Any = dict(TOKENS)
        self.user_status = 200
        self.user_payload: Any = dict(USERINFO)
        self.calls: list[tuple[str, str]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, str(request.url)))
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json=self.discovery, request=request)
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(
                self.token_status, json=self.token_payload, request=request
            )
        return httpx.Response(self.user_status, json=self.user_payload, request=request)


def _service(
    transport: _Transport | None = None, *, ttl: float = 600.0
) -> tuple[OidcAccountService, _Credentials, Context, _Transport, list[Any]]:
    ctx = Context()
    credentials = _Credentials(ctx)
    ctx.provide("credentials", credentials)
    events: list[Any] = []
    ctx.on("oidcAccount/updated", lambda *args: events.append(args))
    fake = transport or _Transport()
    service = OidcAccountService(
        ctx,
        issuer=ISSUER,
        client_id="client-1",
        client_secret="secret-1",
        redirect_uri="http://localhost:8080/account/callback",
        state_ttl_seconds=ttl,
        client=httpx.Client(transport=fake),
    )
    return service, credentials, ctx, fake, events


def _complete(service: OidcAccountService) -> dict[str, Any]:
    url = service.authorization_url("state-1")
    state = parse_qs(urlsplit(url).query)["state"][0]
    return service.complete(state, "code-1")


def test_authorization_url_binds_state_and_pkce() -> None:
    service, _, _, transport, _ = _service()
    url = service.authorization_url("state-1")
    query = parse_qs(urlsplit(url).query)
    assert query["client_id"] == ["client-1"]
    assert query["response_type"] == ["code"]
    assert query["scope"] == ["openid profile email offline_access"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] == ["state-1"]
    assert len(query["code_challenge"][0]) > 40
    assert transport.calls[0][1].endswith("openid-configuration")
    with pytest.raises(ValueError, match="state must be a non-empty string"):
        service.authorization_url("")


def test_completes_exchanges_and_stores_redacted_view() -> None:
    service, credentials, _, transport, events = _service()
    view = _complete(service)
    assert view == VIEW
    record = credentials.read_record("oidc-account/magitech")
    assert record is not None
    assert record["payload"]["refreshToken"] == "refresh-1"
    assert "secret-1" not in str(record)
    assert events
    assert transport.calls[-1][0] == "GET"  # userinfo after token post


def test_complete_rejects_replay_unknown_and_expired_state() -> None:
    service, _, _, _, _ = _service()
    with pytest.raises(OidcAccountError, match="unknown or replayed state"):
        service.complete("missing", "code")
    url = service.authorization_url("state-2")
    state = parse_qs(urlsplit(url).query)["state"][0]
    with pytest.raises(ValueError, match="code must be a non-empty string"):
        service.complete(state, "")
    expired, _, _, _, _ = _service(ttl=-1)
    expired_url = expired.authorization_url("state-3")
    expired_state = parse_qs(urlsplit(expired_url).query)["state"][0]
    with pytest.raises(OidcAccountError, match="state expired"):
        expired.complete(expired_state, "code")


def test_refresh_updates_view_and_preserves_record_on_failure() -> None:
    service, credentials, _, transport, _ = _service()
    _complete(service)
    transport.token_payload = {"access_token": "access-2"}
    transport.user_payload = {**USERINFO, "name": "Jev II"}
    refreshed = service.refresh()
    assert refreshed["name"] == "Jev II"
    assert (
        credentials.read_record("oidc-account/magitech")["payload"]["refreshToken"]
        == "refresh-1"
    )
    transport.token_status = 500
    with pytest.raises(OidcAccountError, match="token endpoint returned 500"):
        service.refresh()
    assert (
        credentials.read_record("oidc-account/magitech")["payload"]["refreshToken"]
        == "refresh-1"
    )


def test_refresh_requires_existing_account_and_refresh_token() -> None:
    service, credentials, _, _, _ = _service()
    with pytest.raises(OidcAccountError, match="no signed-in account"):
        service.refresh()
    credentials.records["oidc-account/magitech"] = {
        "kind": "oidc-account",
        "payload": {"view": dict(VIEW)},
    }
    with pytest.raises(OidcAccountError, match="no refresh token"):
        service.refresh()


def test_view_is_redacted_copy_and_sign_out_clears() -> None:
    service, credentials, _, _, events = _service()
    assert service.view() is None
    credentials.records["oidc-account/magitech"] = {
        "kind": "oidc-account",
        "payload": {"view": dict(VIEW), "refreshToken": "refresh-9"},
    }
    view = service.view()
    assert view == VIEW
    view["email"] = "mutated@example.com"  # type: ignore[index]
    assert service.view()["email"] == "jev@intelligence.ai"
    credentials.records["oidc-account/magitech"] = {
        "kind": "oidc-account",
        "payload": None,
    }
    assert service.view() is None
    credentials.records["oidc-account/magitech"] = {
        "kind": "oidc-account",
        "payload": {"view": None},
    }
    assert service.view() is None
    _complete(service)
    service.sign_out()
    assert credentials.read_record("oidc-account/magitech") is None
    assert events


def test_hydration_reuses_stored_refresh_token() -> None:
    service, credentials, _, transport, _ = _service()
    _complete(service)
    rehydrated = OidcAccountService(
        Context(),
        issuer=ISSUER,
        client_id="client-1",
        client_secret="secret-1",
        redirect_uri="http://localhost:8080/account/callback",
        credentials=credentials,
        client=httpx.Client(transport=transport),
    )
    assert rehydrated.view()["sub"] == "user_123"
    assert rehydrated.refresh()["sub"] == "user_123"


def test_discovery_fail_closed() -> None:
    service, _, _, transport, _ = _service()
    transport.discovery = {**DISCOVERY, "issuer": "https://evil.example"}
    with pytest.raises(OidcAccountError, match="issuer mismatch"):
        service.authorization_url("state-x")
    transport.discovery = {"issuer": ISSUER}
    with pytest.raises(OidcAccountError, match="missing authorization_endpoint"):
        service.authorization_url("state-x")


@pytest.mark.parametrize("status", [404])
def test_discovery_status_and_payload_fail_closed(status: int) -> None:
    service, _, _, _, _ = _service()
    service.client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(status, json={}, request=request)
        )
    )
    with pytest.raises(OidcAccountError, match="discovery returned 404"):
        service.authorization_url("state-x")
    service.client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text="not json", request=request)
        )
    )
    with pytest.raises(OidcAccountError, match="discovery is not valid JSON"):
        service.authorization_url("state-x")


def test_token_and_userinfo_fail_closed() -> None:
    service, _, _, transport, _ = _service()
    transport.token_payload = {}
    with pytest.raises(OidcAccountError, match="access_token"):
        _complete(service)
    service, _, _, transport, _ = _service()
    transport.user_payload = {"email": "no-sub@example.com"}
    with pytest.raises(OidcAccountError, match="userinfo missing sub"):
        _complete(service)
    service, _, _, transport, _ = _service()
    transport.user_status = 401
    with pytest.raises(OidcAccountError, match="userinfo returned 401"):
        _complete(service)


def test_constructor_requires_config_and_owns_client() -> None:
    ctx = Context()
    ctx.provide("credentials", _Credentials(ctx))
    with pytest.raises(ValueError, match="issuer"):
        OidcAccountService(
            ctx, issuer="", client_id="c", client_secret="s", redirect_uri="u"
        )
    service = OidcAccountService(
        ctx,
        issuer=ISSUER,
        client_id="c",
        client_secret="s",
        redirect_uri="u",
    )
    assert service.owns_client
    service.close()


@pytest.mark.asyncio
async def test_component_mounts_and_releases_service() -> None:
    ctx = Context()
    ctx.provide("credentials", _Credentials(ctx))
    with pytest.raises(ValueError, match="client_secret"):
        await apply(
            ctx, issuer=ISSUER, client_id="c", client_secret="", redirect_uri="u"
        )
    await apply(
        ctx,
        issuer=ISSUER,
        client_id="c",
        client_secret="s",
        redirect_uri="u",
    )
    assert ctx.get("oidcAccount", None, strict=False) is not None
    await ctx.flush()


def test_missing_credentials_service_fails_closed() -> None:
    with pytest.raises(ValueError, match="credentials service is not mounted"):
        OidcAccountService(
            Context(),
            issuer=ISSUER,
            client_id="c",
            client_secret="s",
            redirect_uri="u",
        )


def test_close_does_not_release_injected_client() -> None:
    service, _, _, _, _ = _service()
    service.close()
    assert not service.client.is_closed


def test_token_and_userinfo_non_json_fail_closed() -> None:
    service, _, _, _, _ = _service()

    def bad_token(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json=DISCOVERY, request=request)
        return httpx.Response(200, text="not json", request=request)

    service.client = httpx.Client(transport=httpx.MockTransport(bad_token))
    with pytest.raises(OidcAccountError, match="token response is not valid JSON"):
        _complete(service)

    service, _, _, _, _ = _service()

    def bad_userinfo(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json=DISCOVERY, request=request)
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json=TOKENS, request=request)
        return httpx.Response(200, text="not json", request=request)

    service.client = httpx.Client(transport=httpx.MockTransport(bad_userinfo))
    with pytest.raises(OidcAccountError, match="userinfo is not valid JSON"):
        _complete(service)


def test_malformed_credential_record_is_ignored() -> None:
    service, credentials, _, _, _ = _service()
    credentials.records["oidc-account/magitech"] = "not a record"  # type: ignore[assignment]
    assert service.view() is None


@pytest.mark.asyncio
async def test_component_default_scopes_include_refresh() -> None:
    ctx = Context()
    ctx.provide("credentials", _Credentials(ctx))
    await apply(
        ctx,
        issuer=ISSUER,
        client_id="c",
        client_secret="s",
        redirect_uri="u",
    )
    service = ctx.get("oidcAccount", None, strict=False)
    assert service is not None
    assert service.scopes == ("openid", "profile", "email", "offline_access")


@pytest.mark.asyncio
async def test_component_reload_reuses_stored_config() -> None:
    ctx = Context()
    ctx.provide("credentials", _Credentials(ctx))
    ctx.use(
        apply,
        {
            "issuer": ISSUER,
            "client_id": "c",
            "client_secret": "s",
            "redirect_uri": "u",
        },
    )
    await ctx.flush()
    assert ctx.get("oidcAccount", None, strict=False) is not None
    await ctx.flush()  # Animas reload calls apply with no config
    service = ctx.get("oidcAccount", None, strict=False)
    assert service is not None
    assert service.issuer == ISSUER


@pytest.mark.asyncio
async def test_component_without_config_fails_closed() -> None:
    ctx = Context()
    ctx.provide("credentials", _Credentials(ctx))
    with pytest.raises(ValueError, match="no OIDC configuration"):
        await apply(ctx)


@pytest.mark.asyncio
async def test_component_uses_stored_config_when_called_without_args() -> None:
    ctx = Context()
    ctx.provide("credentials", _Credentials(ctx))
    await apply(
        ctx,
        {
            "issuer": ISSUER,
            "client_id": "c",
            "client_secret": "s",
            "redirect_uri": "u",
        },
    )
    await apply(ctx)
    service = ctx.get("oidcAccount", None, strict=False)
    assert service is not None
    assert service.issuer == ISSUER


@pytest.mark.asyncio
async def test_component_rejects_incomplete_config() -> None:
    ctx = Context()
    ctx.provide("credentials", _Credentials(ctx))
    with pytest.raises(ValueError, match="incomplete OIDC configuration"):
        await apply(ctx, {"issuer": ISSUER})


def test_remember_false_keeps_account_in_memory_only() -> None:
    service, credentials, _, _, _ = _service()
    url = service.authorization_url("mem-state", remember=False)
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert service.complete(state, "code")["sub"] == "user_123"
    assert credentials.read_record("oidc-account/magitech") is None
    assert service.view()["sub"] == "user_123"
    assert service.refresh()["sub"] == "user_123"


def test_remember_true_persists_without_access_token() -> None:
    service, credentials, _, _, _ = _service()
    url = service.authorization_url("durable-state", remember=True)
    state = parse_qs(urlsplit(url).query)["state"][0]
    service.complete(state, "code")
    record = credentials.read_record("oidc-account/magitech")
    assert record is not None
    assert "accessToken" not in record["payload"]
    assert record["payload"]["refreshToken"] == "refresh-1"
    assert record["payload"]["remember"] is True
    service.sign_out()
    assert service.view() is None
    assert credentials.read_record("oidc-account/magitech") is None


def test_remember_must_be_bool() -> None:
    service, _, _, _, _ = _service()
    with pytest.raises(ValueError, match="remember must be a bool"):
        service.authorization_url("bad", remember="yes")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_remembered_sign_in_writes_real_credentials_document(
    tmp_path: Path,
) -> None:
    """The real store only accepts its declared record kinds."""
    ctx = Context()
    CredentialService(ctx)
    await ctx.flush()
    document = tmp_path / "creds.yaml"
    await apply_credentials_local(ctx, {"path": str(document), "watch": False})
    service = OidcAccountService(
        ctx,
        issuer=ISSUER,
        client_id="client-1",
        client_secret="secret-1",
        redirect_uri="http://localhost:8080/account/callback",
        credentials=ctx.get("credentials", None, strict=False),
        client=httpx.Client(transport=_Transport()),
    )
    url = service.authorization_url("real-durable")
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert service.complete(state, "code")["sub"] == "user_123"
    assert "oidc-account/magitech" in document.read_text(encoding="utf-8")
