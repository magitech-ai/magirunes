"""Probes for the managed MCP registry and OAuth lifecycle."""

from __future__ import annotations

from typing import Any

import pytest
from animas import Context

from mth_components.mcp_manager import component
from mth_components.mcp_manager.oauth import AuthorizationAttempt, OAuthManager
from mth_components.mcp_manager.registry import (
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

    async def exchange(self, attempt: AuthorizationAttempt) -> dict[str, Any]:
        self.exchanged.append(attempt.id)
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
    status = await oauth.complete("notion", server)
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


@pytest.mark.asyncio
async def test_oauth_cancel_failure_and_errors() -> None:
    credentials, host = Credentials(), Host(fail=RuntimeError("exchange failed"))
    oauth = OAuthManager(credentials, host)
    server = oauth_entry()
    await oauth.start("notion", server)
    status = await oauth.complete("notion", server)
    assert status["state"] == "error"
    assert status["message"] == "Authorization exchange failed"
    assert await oauth.complete("notion", server) == status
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
