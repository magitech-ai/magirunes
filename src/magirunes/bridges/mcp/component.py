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
    # Mount McpBridgeService as a dependency and await ITS activation only -- a
    # narrow await on the dependency fiber (fiber.load()), never a full
    # ctx.flush() inside a fiber (that deadlocks: the child load task cannot
    # activate while the parent apply fiber is pending-executing). Production
    # mounts apply via ctx.use(apply) then ctx.root.flush() (plugin-manager
    # _mount_bundle, service.py:285) and mounts no McpBridgeService outside
    # this component, so apply must activate its own dependency here.
    if not ctx.has("mcp"):
        mcp_fiber = ctx.use(McpBridgeService)
        await mcp_fiber.load()
    if auto_load and ctx.has("mcp"):
        service: McpBridgeService = ctx.mcp
        await service.load_from_layers(config_file)
