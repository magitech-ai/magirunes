"""Unit tests for MCP component entry point."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from animas import Context, FiberState

from magirunes.bridges.mcp.component import apply
from magirunes.bridges.mcp.service import McpBridgeService


async def test_mcp_component_apply() -> None:
    """Direct call with keyword args still works (dependency pre-mounted)."""
    ctx = Context()
    ctx.use(McpBridgeService)  # dependency mounted first
    await ctx.flush()
    with patch(
        "magirunes.bridges.mcp.service.McpBridgeService.load_from_layers",
        new_callable=AsyncMock,
    ) as mock_load:
        await apply(ctx, config_file="mcp.json", auto_load=True)
        await ctx.flush()

        assert ctx.has("mcp")
        mock_load.assert_awaited_once_with("mcp.json")


async def test_mcp_component_apply_no_auto_load() -> None:
    ctx = Context()
    ctx.use(McpBridgeService)
    await ctx.flush()
    with patch(
        "magirunes.bridges.mcp.service.McpBridgeService.load_from_layers",
        new_callable=AsyncMock,
    ) as mock_load:
        await apply(ctx, config_file="mcp.json", auto_load=False)
        await ctx.flush()

        assert ctx.has("mcp")
        mock_load.assert_not_awaited()


async def test_mcp_component_mounts_active_via_ctx_use() -> None:
    """Fiber mount via ctx.use passes a config dict; fiber goes ACTIVE, not FAILED.

    Counterfactual: on the unfixed signature, Animas binds the config dict to
    the typed ``config_file`` param and the fiber ends FAILED instead of ACTIVE.

    McpBridgeService is mounted first (dependency-before-consumer, as production
    compose does); apply() never awaits ctx.flush() internally so there is no
    nested-flush deadlock on the child fiber.
    """
    ctx = Context()
    ctx.use(McpBridgeService)  # dependency mounted first
    await ctx.flush()
    assert ctx.has("mcp")

    with patch(
        "magirunes.bridges.mcp.service.McpBridgeService.load_from_layers",
        new_callable=AsyncMock,
    ) as mock_load:
        fiber = ctx.use(apply, {"config_file": "mcp.json", "auto_load": True})
        await ctx.flush()

        assert fiber.state is FiberState.ACTIVE
        assert ctx.has("mcp")
        mock_load.assert_awaited_once_with("mcp.json")


async def test_mcp_component_mounts_dependency_and_loads_once() -> None:
    """Production-like mount: ctx.use(apply) with NO manual pre-mount.

    apply must mount McpBridgeService as a dependency, await its activation
    (narrow fiber.load() await, never a full ctx.flush() inside a fiber), then
    await load_from_layers exactly once when servers are configured.

    Counterfactual: on the current head, apply checks ctx.has("mcp") before the
    dependency fiber activates, so load_from_layers is awaited 0 times (silent
    skip) and load never runs in real compose.
    """
    ctx = Context()
    with patch(
        "magirunes.bridges.mcp.service.McpBridgeService.load_from_layers",
        new_callable=AsyncMock,
    ) as mock_load:
        fiber = ctx.use(apply, {"config_file": "mcp.json", "auto_load": True})
        await ctx.flush()

        assert fiber.state is FiberState.ACTIVE
        assert ctx.has("mcp")
        # Exactly once: load_from_layers must run in the production-like mount.
        mock_load.assert_awaited_once_with("mcp.json")
