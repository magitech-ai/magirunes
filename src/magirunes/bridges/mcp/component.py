"""Animas component entry point for mcp-bridge."""

from __future__ import annotations

from typing import Any

from animas import Context

from magirunes.bridges.mcp.service import McpBridgeService


async def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Animas component mounting McpBridgeService and loading configured servers.

    Accepts a config dict (passed positionally by Animas on fiber mount) merged
    with keyword arguments, so ``apply(ctx, {"config_file": "mcp.json"})`` and
    ``apply(ctx, config_file="mcp.json")`` behave identically.
    """
    cfg = {**(config or {}), **kwargs}
    config_file = cfg.get("config_file", "mcp.json")
    auto_load = bool(cfg.get("auto_load", True))
    ctx.use(McpBridgeService)
    await ctx.flush()

    if auto_load and ctx.has("mcp"):
        service: McpBridgeService = ctx.mcp
        await service.load_from_layers(config_file)
