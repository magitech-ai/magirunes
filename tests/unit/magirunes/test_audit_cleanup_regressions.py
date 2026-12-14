"""Regression tests for magirunes stack audit cleanup items."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from animas import Context
from magimoire.agent.cancellation import AbortError, AbortSignal
from magimoire.credentials.engine import CredentialRef, CredentialService
from magimoire.tools.service import ToolsService
from magimoire.web.service import apply as apply_web

from magirunes.experimental.liveshare_owner.component import LiveshareOwnerService
from magirunes.experimental.liveshare_owner.gateway import SessionOwnerGateway
from magirunes.experimental.liveshare_relay.service import LiveshareRelayService
from magirunes.experimental.liveshare_relay.storage import JsonFileRelayStorage
from magirunes.guards.redaction.component import apply as apply_redaction
from magirunes.guards.truncation.component import apply as apply_truncation
from magirunes.mcp_manager.component import DeclarativeOAuthHost, ManagedMcpService
from magirunes.mcp_manager.registry import (
    McpManagerError,
    McpOAuthConfig,
    McpServerEntry,
)
from magirunes.providers.kilo.provider import KiloAdapter, KiloProvider
from magirunes.tools.web_search.component import (
    KeylessWebSearchProvider,
)
from magirunes.tools.web_search.component import (
    apply as apply_web_search,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("trunc_first", [False, True])
async def test_chained_redaction_and_truncation_guards_compose(
    monkeypatch: pytest.MonkeyPatch,
    trunc_first: bool,
) -> None:
    """Chained post-execute guards read res['content'] in either order."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-value-1234567890")
    ctx = Context()
    ToolsService(ctx)
    if trunc_first:
        apply_truncation(ctx, {"max_lines": 2, "max_bytes": 500})
        apply_redaction(ctx)
    else:
        apply_redaction(ctx)
        apply_truncation(ctx, {"max_lines": 2, "max_bytes": 500})

    lines = "line1 sk-secret-value-1234567890\nline2\nline3\nline4\n"
    payload = {"content": [{"type": "text", "text": lines}]}

    async def _default(_exec: Any, result: Any) -> dict[str, Any]:
        return {"kind": "accept", "content": result["content"]}

    decision = await ctx.waterfall(
        "tools/post-execute",
        {"name": "bash"},
        payload,
        default_handler=_default,
    )
    text = decision["content"][0]["text"]
    assert "sk-secret-value-1234567890" not in text
    assert "[Output truncated:" in text


@pytest.mark.asyncio
async def test_web_search_registers_on_ctx_web_not_ctx_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """web_search component registers KeylessWebSearchProvider on ctx.web."""
    ctx = Context()
    ctx.use(apply_web)
    ctx.use(apply_web_search, {"max_results": 2})
    await ctx.flush()

    providers = ctx.web.list_providers()["search"]
    assert [p["id"] for p in providers] == ["keyless-web-search"]

    provider = ctx.web.select_search_provider(None)
    assert isinstance(provider, KeylessWebSearchProvider)
    assert provider.available() is True
    assert await provider.ready(None) is True

    empty = await provider.search({"query": "   "})
    assert empty == {"content": "", "sources": [], "truncated": False}

    def _fake_search(_args: dict[str, Any]) -> str:
        return (
            "Alpha: https://alpha.example\n"
            "Beta: https://beta.example\n"
            "Gamma: https://gamma.example\n"
            "non-url line"
        )

    monkeypatch.setattr(
        "magirunes.tools.web_search.component.handle_web_search", _fake_search
    )
    res = await provider.search({"query": "magimoire"})
    assert len(res["sources"]) == 2
    assert res["truncated"] is True
    assert res["sources"][0]["url"] == "https://alpha.example"

    sig = AbortSignal()
    sig.abort("cancelled")
    with pytest.raises(AbortError):
        await provider.search({"query": "magimoire"}, signal=sig)


def test_liveshare_owner_and_relay_durable_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Liveshare owner uses profile state/creds; relay wires SessionOwnerGateway."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "https://relay.magitech.test")

    ctx = Context()
    creds = CredentialService(ctx)
    creds.set(CredentialRef("MAGI_LIVESHARE_OWNER_TOKEN"), "tok-owner-123")
    owner = LiveshareOwnerService(ctx)
    assert str(tmp_path) in str(owner.operations.path)
    assert owner.operations.owner_token == "tok-owner-123"
    assert owner.operations.relay == "https://relay.magitech.test"

    relay_state = tmp_path / "relay.json"
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_STATE", str(relay_state))
    ctx2 = Context()
    ctx2.provide("sessions", object())
    relay = LiveshareRelayService(ctx2)
    assert isinstance(relay.gateway, SessionOwnerGateway)
    assert isinstance(relay.app.storage, JsonFileRelayStorage)
    assert relay.app.relay_url == "https://relay.magitech.test"


@pytest.mark.asyncio
async def test_mcp_manager_declarative_oauth_from_yaml_config() -> None:
    """ManagedMcpService configures DeclarativeOAuthHost from YAML oauth config."""
    ctx = Context()
    CredentialService(ctx)
    # Empty oauth config leaves oauth unset
    svc_empty = ManagedMcpService(ctx, {"oauth": {}})
    assert svc_empty.oauth is None

    svc = ManagedMcpService(
        ctx,
        {
            "oauth": {
                "redirectUri": "http://127.0.0.1:8765/callback",
                "authorizeUrl": "https://auth.example/authorize",
            }
        },
    )
    oauth = svc.require_oauth()
    entry = McpServerEntry(
        transport="streamable-http",
        url="https://mcp.example",
        oauth=McpOAuthConfig(credential_key="mcp/demo"),
    )
    started = await oauth.start("demo", entry)
    assert "https://auth.example/authorize" in started["authorizationUrl"]

    async def token_response(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"access_token": "secret", "token_type": "bearer"}
        )

    host = DeclarativeOAuthHost(
        redirect_uri="http://127.0.0.1:8765/cb",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(token_response)),
    )
    attempt = await host.begin("demo", entry)
    exchanged = await host.exchange(attempt, "code-1")
    assert exchanged["access_token"] == "secret"
    assert exchanged["token_type"] == "bearer"
    with pytest.raises(McpManagerError, match="unknown or cancelled"):
        await host.exchange(attempt, "code-1")
    await host.cancel(attempt)
    no_url_entry = McpServerEntry(transport="stdio", command="echo")
    with pytest.raises(McpManagerError, match="requires a URL"):
        await host.begin("bare", no_url_entry)


@pytest.mark.asyncio
async def test_kilo_explicit_text_only_and_index_categories() -> None:
    """Kilo declares supports_tools=False and index.json categories are fixed."""
    assert KiloProvider.supports_tools is False
    assert KiloAdapter.supports_tools is False
    models = await KiloAdapter().list_models("kilo-cli")
    assert models[0]["provider"] == "kilo-cli"
    assert models[0]["badge"] == "text-only"

    idx = json.loads(
        (Path(__file__).parents[3] / "src" / "magirunes" / "index.json").read_text(
            encoding="utf-8"
        )
    )
    for deleted in (
        "approval-guard",
        "opentelemetry-bridge",
        "repeat-tool-reminder",
        "timeout-policy",
    ):
        for cat in idx.values():
            if isinstance(cat, dict):
                assert deleted not in cat
    assert "otel" in idx.get("services", {})
    assert "plugin-manager" in idx.get("services", {})
    assert "session-telemetry-otel" in idx.get("services", {})
    assert "upstream-skills" in idx.get("skills", {})
