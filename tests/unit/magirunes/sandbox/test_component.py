"""Unit tests for sandbox component registration."""

from __future__ import annotations

from animas import Context, FiberState

from magirunes.sandbox.component import apply
from magirunes.sandbox.ladder import PrivilegeLevel, SandboxService


async def test_sandbox_component_apply() -> None:
    """Direct call with keyword args still works (kwargs merged into config)."""
    ctx = Context()
    apply(ctx, max_level="network", enforce=True)
    await ctx.flush()

    assert ctx.has("sandboxLadder")
    svc: SandboxService = ctx.sandboxLadder
    assert svc.max_level == PrivilegeLevel.NETWORK
    assert svc.enforce is True


async def test_sandbox_component_apply_config_dict() -> None:
    """Direct call with a positional config dict works (merge path)."""
    ctx = Context()
    apply(ctx, {"max_level": "network", "enforce": True})
    await ctx.flush()

    assert ctx.has("sandboxLadder")
    svc: SandboxService = ctx.sandboxLadder
    assert svc.max_level == PrivilegeLevel.NETWORK
    assert svc.enforce is True


async def test_sandbox_component_mounts_active_via_ctx_use() -> None:
    """Fiber mount via ctx.use passes a config dict; fiber must go ACTIVE, not FAILED.

    Counterfactual: on the unfixed signature, Animas binds the config dict to
    the typed ``max_level`` param, ``dict.lower()`` raises, and the fiber ends
    FAILED instead of ACTIVE.
    """
    ctx = Context()
    fiber = ctx.use(apply, {"max_level": "network", "enforce": True})
    await ctx.flush()

    assert fiber.state is FiberState.ACTIVE
    assert ctx.has("sandboxLadder")
    svc: SandboxService = ctx.sandboxLadder
    assert svc.max_level == PrivilegeLevel.NETWORK
    assert svc.enforce is True
