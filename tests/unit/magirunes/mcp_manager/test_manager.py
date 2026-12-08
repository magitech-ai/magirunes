"""Probes for the managed MCP registry and OAuth lifecycle."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
from animas import Context
from magimoire.credentials.engine import CredentialService

from magirunes.mcp_manager import component
from magirunes.mcp_manager.component import (
    DeclarativeOAuthHost,
    ManagedMcpService,
    _token_url_from_authorize,
)
from magirunes.mcp_manager.oauth import (
    AuthorizationAttempt,
    OAuthHost,
    OAuthManager,
)
from magirunes.mcp_manager.registry import (
    ManagedMcpRegistry,
    McpManagerError,
    McpOAuthConfig,
    McpServerEntry,
)


class Credentials:
    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self.events: list[str] = []

    def modify_record(self, key: str, mutation: Any) -> Any:
        current = self.records.get(key)
        updated = mutation(current)
        if updated is None:
            self.records.pop(key, None)
        else:
            self.records[key] = updated
        self.events.append(key)
        return updated


class Host:
    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.begun: list[str] = []
        self.cancelled: list[str] = []
        self.exchanged: list[str] = []
        self.count = 0

    async def begin(self, server: str, entry: McpServerEntry) -> AuthorizationAttempt:
        self.count += 1
        self.begun.append(server)
        return AuthorizationAttempt(
            f"attempt-{self.count}", f"https://auth.test/{self.count}"
        )

    async def cancel(self, attempt: AuthorizationAttempt) -> None:
        self.cancelled.append(attempt.id)

    async def exchange(
        self, attempt: AuthorizationAttempt, code: str = ""
    ) -> dict[str, Any]:
        self.exchanged.append(attempt.id)
        self.last_code = code
        if self.fail is not None:
            raise self.fail
        return {"access_token": "secret", "token_type": "bearer"}


def entry(**overrides: Any) -> McpServerEntry:
    value: dict[str, Any] = {
        "transport": "streamable-http",
        "url": "https://mcp.test/mcp",
    }
    value.update(overrides)
    return McpServerEntry(**value)


def oauth_entry(server: str = "notion") -> McpServerEntry:
    return entry(oauth=McpOAuthConfig(f"mcp-client/{server}"))


def test_registry_validation_and_views() -> None:
    registry = ManagedMcpRegistry()
    server = oauth_entry()
    dispose = registry.register("notion", server)
    assert registry.has("notion")
    assert registry.names() == ["notion"]
    assert registry.get("notion") is server
    view = registry.views()[0]
    assert view["oauth"] == {"credentialKey": "mcp-client/notion"}
    assert view["toolLoading"] == "on-demand"
    assert "secret" not in str(view)
    assert registry.with_oauth() == ["notion"]
    assert dispose() is None
    assert registry.names() == []

    stdio = McpServerEntry(
        transport="stdio", command="npx", args=("-y", "tool"), cwd="/tmp"
    )
    registry.register("local", stdio)
    assert registry.views()[0]["command"] == "npx"
    assert registry.with_oauth() == []


@pytest.mark.parametrize(
    "bad,reason",
    [
        (McpServerEntry(transport="stdio"), "command"),
        (entry(transport="bogus"), "transport"),  # type: ignore[arg-type]
        (entry(url="https://u:p@mcp.test"), "credentials"),
        (entry(url="not a url"), "absolute"),
        (entry(tool_loading="wrong"), "toolLoading"),  # type: ignore[arg-type]
        (entry(command="npx"), "stdio fields"),
        (
            McpServerEntry(
                transport="stdio",
                command="npx",
                oauth=McpOAuthConfig("mcp-client/x"),
            ),
            "requires streamable-http",
        ),
        (
            McpServerEntry(transport="stdio", command="npx", headers={"x": "y"}),
            "stdio rejects HTTP fields",
        ),
    ],
)
def test_registry_rejects_bad_entries(bad: McpServerEntry, reason: str) -> None:
    with pytest.raises(McpManagerError) as raised:
        ManagedMcpRegistry.validate({"server": bad})
    assert reason in str(raised.value)


def test_registry_conflicts() -> None:
    registry = ManagedMcpRegistry()
    registry.register("a", oauth_entry("a"))
    with pytest.raises(McpManagerError, match="already configured"):
        registry.register("a", oauth_entry("b"))
    with pytest.raises(McpManagerError, match="already assigned"):
        registry.register("b", oauth_entry("a"))
    with pytest.raises(McpManagerError, match="not registered"):
        registry.get("missing")
    with pytest.raises(McpManagerError, match="non-blank"):
        ManagedMcpRegistry.validate({"": entry()})
    with pytest.raises(McpManagerError, match="McpServerEntry"):
        ManagedMcpRegistry.validate({"x": "not an entry"})  # type: ignore[dict-item]
    with pytest.raises(McpManagerError, match="<owner>/<id>"):
        McpOAuthConfig("bad")


@pytest.mark.asyncio
async def test_oauth_lifecycle() -> None:
    credentials, host = Credentials(), Host()
    oauth = OAuthManager(credentials, host)
    server = oauth_entry()
    status = await oauth.start("notion", server)
    assert status["state"] == "connecting"
    assert status["authorizationUrl"] == "https://auth.test/1"
    assert credentials.records["mcp-client/notion"]["attempt"] == "attempt-1"
    status = await oauth.complete("notion", server, "code-1")
    assert status["state"] == "connected"
    assert credentials.records["mcp-client/notion"]["access_token"] == "secret"
    assert "access_token" not in str(status)
    status = await oauth.sign_out("notion", server)
    assert status["state"] == "not-connected"
    assert credentials.records == {}
    status = await oauth.restart("notion", server)
    assert status["state"] == "connecting"
    assert oauth.status("notion", server)["state"] == "connecting"

    await oauth.start("notion", server)
    assert host.cancelled == ["attempt-2"]
    assert host.last_code == "code-1"


@pytest.mark.asyncio
async def test_oauth_cancel_failure_and_errors() -> None:
    credentials, host = Credentials(), Host(fail=RuntimeError("exchange failed"))
    oauth = OAuthManager(credentials, host)
    server = oauth_entry()
    await oauth.start("notion", server)
    status = await oauth.complete("notion", server, "code-1")
    assert status["state"] == "error"
    assert status["message"] == "exchange failed"
    assert await oauth.complete("notion", server, "code-1") == status
    assert (await oauth.cancel("notion", server))["state"] == "error"
    with pytest.raises(McpManagerError, match="no OAuth"):
        await oauth.start("local", entry())


@pytest.mark.asyncio
async def test_component_mount() -> None:
    ctx = Context()
    credentials, host = Credentials(), Host()
    ctx.reflect.provide("credentials", credentials, None)
    await component.apply(ctx, {"oauthHost": host})
    service = ctx.get("mcpManager")
    service.register("notion", oauth_entry())
    assert service.entries()[0]["name"] == "notion"
    assert (await service.require_oauth().start("notion", oauth_entry()))[
        "state"
    ] == "connecting"

    bare = Context()
    await component.apply(bare)
    with pytest.raises(McpManagerError, match="requires an oauthHost"):
        ctx2 = bare.get("mcpManager")
        ctx2.require_oauth()


@pytest.mark.asyncio
async def test_cancel_without_attempt_and_double_dispose() -> None:
    credentials, host = Credentials(), Host()
    oauth = OAuthManager(credentials, host)
    server = oauth_entry()
    assert (await oauth.cancel("notion", server))["state"] == "not-connected"

    registry = ManagedMcpRegistry()
    dispose = registry.register("notion", server)
    dispose()
    dispose()
    assert registry.names() == []

    with pytest.raises(McpManagerError, match="absolute"):
        ManagedMcpRegistry.validate({"bad": entry(url="http://[bad")})


@pytest.mark.asyncio
async def test_cancel_active_attempt() -> None:
    credentials, host = Credentials(), Host()
    oauth = OAuthManager(credentials, host)
    server = oauth_entry()
    await oauth.start("notion", server)
    status = await oauth.cancel("notion", server)
    assert status["state"] == "not-connected"
    assert host.cancelled == ["attempt-1"]


@pytest.mark.asyncio
async def test_sign_out_cancels_active_attempt() -> None:
    credentials, host = Credentials(), Host()
    oauth = OAuthManager(credentials, host)
    server = oauth_entry()
    await oauth.start("notion", server)
    status = await oauth.sign_out("notion", server)
    assert status["state"] == "not-connected"
    assert host.cancelled == ["attempt-1"]


def _make_managed_service(
    ctx: Context,
    host: OAuthHost,
) -> ManagedMcpService:
    return ManagedMcpService(ctx, {"oauthHost": host})


def _oauth_entry() -> McpServerEntry:
    return McpServerEntry(
        transport="streamable-http",
        url="https://mcp.example",
        oauth=McpOAuthConfig(credential_key="mcp/demo"),
    )


@pytest.mark.asyncio
async def test_declarative_oauth_exchange_connected_and_persisted() -> None:
    """YAML-configured host: begin, exchange (mock token), connected, persisted."""
    ctx = Context()
    credentials = CredentialService(ctx)

    async def token_response(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://auth.example/token"
        return httpx.Response(
            200,
            json={
                "access_token": "at-secret",
                "refresh_token": "rt-secret",
                "expires_in": 3600,
                "token_type": "bearer",
            },
        )

    host = DeclarativeOAuthHost(
        redirect_uri="http://127.0.0.1:8765/cb",
        authorize_url_template="https://auth.example/authorize",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(token_response)),
    )
    svc = _make_managed_service(ctx, host)
    oauth = svc.require_oauth()
    assert oauth is not None
    server = _oauth_entry()

    status = await oauth.start("notion", server)
    assert status["state"] == "connecting"
    assert "https://auth.example/authorize" in status["authorizationUrl"]
    record = credentials.read_record("mcp/demo")
    assert record is not None
    assert record["kind"] == "mcp-oauth"
    assert record["server"] == "notion"
    assert record["attempt"] is not None

    status = await oauth.complete("notion", server, "auth-code-123")
    assert status["state"] == "connected"
    record = credentials.read_record("mcp/demo")
    assert record is not None
    assert record["access_token"] == "at-secret"
    assert record["refresh_token"] == "rt-secret"
    assert record["expires_in"] == 3600
    assert record["token_type"] == "bearer"
    # The attempt is cleared once the grant is stored.
    assert oauth.status("notion", server)["state"] == "connected"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body,expected_fragment",
    [
        (
            {"error": "invalid_grant", "error_description": "bad authorization code"},
            "bad authorization code",
        ),
        ({"error": "invalid_client"}, "invalid_client"),
        # Body is a dict but neither error nor error_description is usable:
        # the elif is False, so the status-only detail stands.
        ({}, "HTTP 400"),
        (None, "HTTP 400"),
    ],
)
async def test_declarative_oauth_exchange_token_endpoint_error(body, expected_fragment):
    """Token-endpoint error -> actionable failure status, not a fake connected.

    Provider ``error_description`` surfaces in the status detail; non-JSON or
    error-without-description bodies fall back to the status-only message.
    """
    ctx = Context()
    credentials = CredentialService(ctx)

    async def error_response(request: httpx.Request) -> httpx.Response:
        if body is None:
            return httpx.Response(400, text="not json")
        return httpx.Response(400, json=body)

    host = DeclarativeOAuthHost(
        redirect_uri="http://127.0.0.1:8765/cb",
        authorize_url_template="https://auth.example/authorize",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(error_response)),
    )
    svc = _make_managed_service(ctx, host)
    oauth = svc.require_oauth()
    server = _oauth_entry()

    await oauth.start("notion", server)
    status = await oauth.complete("notion", server, "bad-code")
    assert status["state"] == "error"
    # Provider error description surfaces in the status detail.
    assert "HTTP 400" in status["message"]
    assert expected_fragment in status["message"]
    # No grant stored: the attempt record remains but never gets access_token.
    assert "access_token" not in (credentials.read_record("mcp/demo") or {})


def test_declarative_oauth_missing_credentials_configure_time_error() -> None:
    """OAuth configured without credentials -> configure-time error."""
    ctx = Context()  # no credentials service mounted
    with pytest.raises(McpManagerError, match="credentials service is mounted"):
        ManagedMcpService(
            ctx,
            {
                "oauth": {
                    "redirectUri": "http://127.0.0.1:8765/cb",
                    "authorizeUrl": "https://auth.example/authorize",
                }
            },
        )


def test_token_url_derived_from_authorize_url() -> None:
    """Token endpoint is derived from the authorize URL."""
    assert _token_url_from_authorize("https://auth.example/authorize") == (
        "https://auth.example/token"
    )
    assert _token_url_from_authorize("https://auth.example/oauth/authorize") == (
        "https://auth.example/oauth/token"
    )
    assert _token_url_from_authorize("https://auth.example/custom-path") == (
        "https://auth.example/custom-path/token"
    )
    # Query strings and fragments belong to the authorize request,
    # not the token request.
    assert (
        _token_url_from_authorize(
            "https://auth.example/authorize?client_id=x&state=abc"
        )
        == "https://auth.example/token"
    )
    assert (
        _token_url_from_authorize("https://auth.example/authorize#fragment")
        == "https://auth.example/token"
    )


@pytest.mark.asyncio
async def test_declarative_oauth_exchange_invalid_json() -> None:
    """Token endpoint returns non-JSON -> actionable error, not connected."""
    ctx = Context()
    credentials = CredentialService(ctx)

    async def non_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="not-json",
            headers={"content-type": "text/plain"},
        )

    host = DeclarativeOAuthHost(
        redirect_uri="http://127.0.0.1:8765/cb",
        authorize_url_template="https://auth.example/authorize",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(non_json)),
    )
    svc = _make_managed_service(ctx, host)
    oauth = svc.require_oauth()
    server = _oauth_entry()

    await oauth.start("notion", server)
    status = await oauth.complete("notion", server, "code-1")
    assert status["state"] == "error"
    assert status["message"] == "oauth: invalid token JSON"
    assert "access_token" not in (credentials.read_record("mcp/demo") or {})


@pytest.mark.asyncio
async def test_declarative_oauth_exchange_missing_access_token() -> None:
    """Token endpoint returns JSON without access_token -> actionable error."""
    ctx = Context()
    credentials = CredentialService(ctx)

    async def no_token(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": "server_error"})

    host = DeclarativeOAuthHost(
        redirect_uri="http://127.0.0.1:8765/cb",
        authorize_url_template="https://auth.example/authorize",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(no_token)),
    )
    svc = _make_managed_service(ctx, host)
    oauth = svc.require_oauth()
    server = _oauth_entry()

    await oauth.start("notion", server)
    status = await oauth.complete("notion", server, "code-1")
    assert status["state"] == "error"
    assert status["message"] == "oauth: token response missing access_token"
    assert "access_token" not in (credentials.read_record("mcp/demo") or {})


@pytest.mark.asyncio
async def test_declarative_oauth_refresh_connected_and_rotated() -> None:
    """Expired grant + refresh_token -> refresh POST -> connected, rotated."""
    ctx = Context()
    credentials = CredentialService(ctx)
    key = "mcp/demo"
    server = _oauth_entry()

    credentials.modify_record(
        key,
        lambda _current: {
            "kind": "mcp-oauth",
            "server": "notion",
            "access_token": "old-access",
            "refresh_token": "old-refresh",
            "expires_in": 3600,
            "expires_at": int(time.time()) - 1,  # already expired
            "token_type": "bearer",
        },
    )
    assert credentials.read_record(key) is not None

    async def refresh_response(request: httpx.Request) -> httpx.Response:
        body = (await request.aread()).decode()
        assert "grant_type=refresh_token" in body
        assert "refresh_token=old-refresh" in body
        return httpx.Response(
            200,
            json={
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "expires_in": 7200,
                "token_type": "bearer",
            },
        )

    host = DeclarativeOAuthHost(
        redirect_uri="http://127.0.0.1:8765/cb",
        authorize_url_template="https://auth.example/authorize",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(refresh_response)),
    )
    svc = _make_managed_service(ctx, host)
    oauth = svc.require_oauth()

    status = await oauth.refresh("notion", server)
    assert status["state"] == "connected"
    record = credentials.read_record(key)
    assert record is not None
    assert record["access_token"] == "new-access"
    assert record["refresh_token"] == "new-refresh"
    assert record["expires_in"] == 7200
    assert isinstance(record["expires_at"], int)
    assert record["expires_at"] > int(time.time())


@pytest.mark.asyncio
async def test_declarative_oauth_refresh_endpoint_error() -> None:
    """Refresh endpoint error -> error status with provider detail, grant preserved."""
    ctx = Context()
    credentials = CredentialService(ctx)
    key = "mcp/demo"
    server = _oauth_entry()

    credentials.modify_record(
        key,
        lambda _current: {
            "kind": "mcp-oauth",
            "server": "notion",
            "access_token": "old-access",
            "refresh_token": "old-refresh",
            "expires_in": 7200,
            "expires_at": int(time.time()) + 7200,
            "token_type": "bearer",
        },
    )

    async def error_response(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"error": "invalid_grant", "error_description": "token expired"},
        )

    host = DeclarativeOAuthHost(
        redirect_uri="http://127.0.0.1:8765/cb",
        authorize_url_template="https://auth.example/authorize",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(error_response)),
    )
    svc = _make_managed_service(ctx, host)
    oauth = svc.require_oauth()

    status = await oauth.refresh("notion", server)
    assert status["state"] == "error"
    assert "HTTP 400" in status["message"]
    assert "token expired" in status["message"]
    # Existing grant preserved on failure.
    record = credentials.read_record(key)
    assert record is not None
    assert record["access_token"] == "old-access"


@pytest.mark.asyncio
async def test_declarative_oauth_refresh_missing_refresh_token() -> None:
    """No refresh_token on record -> clear actionable error, no network."""
    ctx = Context()
    credentials = CredentialService(ctx)
    key = "mcp/demo"
    server = _oauth_entry()

    credentials.modify_record(
        key,
        lambda _current: {
            "kind": "mcp-oauth",
            "server": "notion",
            "access_token": "old-access",
            "expires_in": 7200,
            "expires_at": int(time.time()) + 7200,
            "token_type": "bearer",
        },
    )

    host = DeclarativeOAuthHost(
        redirect_uri="http://127.0.0.1:8765/cb",
        authorize_url_template="https://auth.example/authorize",
    )
    svc = _make_managed_service(ctx, host)
    oauth = svc.require_oauth()

    status = await oauth.refresh("notion", server)
    assert status["state"] == "error"
    assert status["message"] == "refresh token missing"
    # Grant preserved (nothing to rotate).
    record = credentials.read_record(key)
    assert record is not None
    assert record["access_token"] == "old-access"


@pytest.mark.asyncio
async def test_declarative_oauth_status_expired() -> None:
    """Status reports expired when expires_at is past, connected otherwise."""
    ctx = Context()
    credentials = CredentialService(ctx)
    key = "mcp/demo"
    server = _oauth_entry()

    # No expires_at -> connected whenever access_token present.
    credentials.modify_record(
        key,
        lambda _current: {
            "kind": "mcp-oauth",
            "server": "notion",
            "access_token": "token",
            "token_type": "bearer",
        },
    )
    oauth = OAuthManager(credentials, DeclarativeOAuthHost(redirect_uri="http://x"))
    assert oauth.status("notion", server)["state"] == "connected"

    # Expired -> expired state.
    credentials.modify_record(
        key,
        lambda _current: {
            "kind": "mcp-oauth",
            "server": "notion",
            "access_token": "token",
            "refresh_token": "rt",
            "expires_in": 3600,
            "expires_at": int(time.time()) - 1,
            "token_type": "bearer",
        },
    )
    assert oauth.status("notion", server)["state"] == "expired"

    # Future expiry -> connected.
    credentials.modify_record(
        key,
        lambda _current: {
            "kind": "mcp-oauth",
            "server": "notion",
            "access_token": "token",
            "refresh_token": "rt",
            "expires_in": 3600,
            "expires_at": int(time.time()) + 3600,
            "token_type": "bearer",
        },
    )
    assert oauth.status("notion", server)["state"] == "connected"


@pytest.mark.asyncio
async def test_declarative_oauth_refresh_no_url_raises() -> None:
    """No authorize URL template and no entry URL -> raises on refresh."""
    ctx = Context()
    credentials = CredentialService(ctx)
    key = "mcp/demo"
    server = McpServerEntry(
        transport="streamable-http", url="", oauth=McpOAuthConfig("mcp/demo")
    )

    credentials.modify_record(
        key,
        lambda _current: {
            "kind": "mcp-oauth",
            "server": "notion",
            "access_token": "token",
            "refresh_token": "rt",
            "expires_in": 3600,
            "expires_at": int(time.time()) + 3600,
            "token_type": "bearer",
        },
    )

    host = DeclarativeOAuthHost(redirect_uri="http://127.0.0.1:8765/cb")
    svc = _make_managed_service(ctx, host)
    oauth = svc.require_oauth()

    status = await oauth.refresh("notion", server)
    assert status["state"] == "error"
    assert "server entry requires a URL to refresh" in status["message"]
