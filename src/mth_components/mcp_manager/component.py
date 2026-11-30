"""Animas component entry for the managed MCP registry and OAuth lifecycle."""

from __future__ import annotations

from typing import Any

from animas import Context, Service

from mth_components.mcp_manager.oauth import OAuthHost, OAuthManager
from mth_components.mcp_manager.registry import (
    ManagedMcpRegistry,
    McpManagerError,
    McpServerEntry,
)


class ManagedMcpService(Service):
    """``ctx.mcpManager``: registry plus optional OAuth lifecycle."""

    def __init__(self, ctx: Context, config: dict[str, Any] | None = None) -> None:
        super().__init__(ctx, "mcpManager")
        cfg = dict(config or {})
        self.registry = ManagedMcpRegistry(effect=ctx.effect)
        self.oauth: OAuthManager | None = None
        host: OAuthHost | None = cfg.get("oauthHost")
        credentials = ctx.get("credentials", None, strict=False)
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
                "oauth", "requires an oauthHost and the credentials service"
            )
        return self.oauth


async def apply(ctx: Context, config: dict[str, Any] | None = None) -> None:
    """Mount the managed MCP registry on ``ctx.mcpManager``."""
    ManagedMcpService(ctx, config)


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["ManagedMcpService", "apply"]
