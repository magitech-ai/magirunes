"""Animas component entry for the managed MCP registry and OAuth lifecycle."""

from __future__ import annotations

import os
import secrets
from typing import Any
from urllib.parse import urlencode

from animas import Context, Service

from magirunes.mcp_manager.oauth import AuthorizationAttempt, OAuthHost, OAuthManager
from magirunes.mcp_manager.registry import (
    ManagedMcpRegistry,
    McpManagerError,
    McpServerEntry,
)


class DeclarativeOAuthHost:
    """YAML-configurable OAuth host built from declarative profile settings."""

    def __init__(
        self,
        *,
        redirect_uri: str,
        authorize_url_template: str | None = None,
    ) -> None:
        self.redirect_uri = redirect_uri
        self.authorize_url_template = authorize_url_template
        self._pending: dict[str, dict[str, Any]] = {}

    async def begin(self, server: str, entry: McpServerEntry) -> AuthorizationAttempt:
        attempt_id = f"oauth-{secrets.token_hex(8)}"
        base_url = self.authorize_url_template or (
            entry.url.rstrip("/") + "/oauth/authorize" if entry.url else ""
        )
        if not base_url:
            raise McpManagerError(
                server, "server entry requires a URL to begin OAuth authorization"
            )
        query = urlencode({"state": attempt_id, "redirect_uri": self.redirect_uri})
        url = f"{base_url}?{query}"
        self._pending[attempt_id] = {
            "server": server,
            "redirect_uri": self.redirect_uri,
        }
        return AuthorizationAttempt(id=attempt_id, authorization_url=url)

    async def cancel(self, attempt: AuthorizationAttempt) -> None:
        self._pending.pop(attempt.id, None)

    async def exchange(self, attempt: AuthorizationAttempt) -> dict[str, Any]:
        pending = self._pending.pop(attempt.id, None)
        if pending is None:
            raise McpManagerError(
                "oauth", f"unknown or cancelled authorization attempt {attempt.id}"
            )
        return {
            "attemptId": attempt.id,
            "server": pending["server"],
            "redirectUri": pending["redirect_uri"],
        }


class ManagedMcpService(Service):
    """``ctx.mcpManager``: registry plus optional OAuth lifecycle."""

    def __init__(self, ctx: Context, config: dict[str, Any] | None = None) -> None:
        super().__init__(ctx, "mcpManager")
        cfg = dict(config or {})
        self.registry = ManagedMcpRegistry(effect=ctx.effect)
        self.oauth: OAuthManager | None = None
        host: OAuthHost | None = cfg.get("oauthHost")
        credentials = ctx.get("credentials", None, strict=False)
        if host is None and credentials is not None:
            oauth_cfg = cfg.get("oauth")
            redirect_uri = (
                oauth_cfg.get("redirectUri")
                if isinstance(oauth_cfg, dict)
                else cfg.get("oauthRedirectUri")
            ) or os.environ.get("MAGI_MCP_OAUTH_REDIRECT_URL")
            if isinstance(redirect_uri, str) and redirect_uri.strip():
                authorize_tpl = (
                    oauth_cfg.get("authorizeUrl")
                    if isinstance(oauth_cfg, dict)
                    else None
                )
                host = DeclarativeOAuthHost(
                    redirect_uri=redirect_uri.strip(),
                    authorize_url_template=(
                        str(authorize_tpl).strip()
                        if isinstance(authorize_tpl, str) and authorize_tpl.strip()
                        else None
                    ),
                )
        if host is not None and credentials is not None:
            self.oauth = OAuthManager(credentials, host)
        self.tool_loading_default = cfg.get("toolLoading", "on-demand")

    def register(self, name: str, entry: McpServerEntry) -> Any:
        """Register a server entry; returns a disposer."""
        return self.registry.register(name, entry)

    def entries(self) -> list[dict[str, Any]]:
        """Management-surface view of all registered servers."""
        return self.registry.views()

    def require_oauth(self) -> OAuthManager:
        """Return the OAuth lifecycle or explain why it is unavailable."""
        if self.oauth is None:
            raise McpManagerError(
                "oauth", "requires an oauthHost or oauth.redirectUri and credentials"
            )
        return self.oauth


async def apply(ctx: Context, config: dict[str, Any] | None = None) -> None:
    """Mount the managed MCP registry on ``ctx.mcpManager``."""
    ManagedMcpService(ctx, config)


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["DeclarativeOAuthHost", "ManagedMcpService", "apply"]
