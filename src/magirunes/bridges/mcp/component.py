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
    # Mount McpBridgeService as a dependency (callers flush to activate it).
    # apply() never awaits ctx.flush() internally: mounting via ctx.use(apply)
    # must not deadlock on its own child fiber (the child cannot activate while
    # the parent apply fiber is pending-executing).
    if not ctx.has("mcp"):
        ctx.use(McpBridgeService)
    if auto_load and ctx.has("mcp"):
        service: McpBridgeService = ctx.mcp
        await service.load_from_layers(config_file)
