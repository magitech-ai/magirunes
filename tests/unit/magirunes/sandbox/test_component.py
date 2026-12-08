"""Unit tests for sandbox component registration."""

from __future__ import annotations

from animas import Context

from magirunes.sandbox.component import apply
from magirunes.sandbox.ladder import PrivilegeLevel, SandboxService


async def test_sandbox_component_apply() -> None:
    ctx = Context()
    apply(ctx, max_level="network", enforce=True)
    await ctx.flush()

    assert ctx.has("sandboxLadder")
    svc: SandboxService = ctx.sandboxLadder
    assert svc.max_level == PrivilegeLevel.NETWORK
    assert svc.enforce is True
