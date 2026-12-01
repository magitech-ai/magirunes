"""Component mounting tests for jev-goal-verifier."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from animas import Context

from mth_components.guards.jev_goal_verifier.component import apply


def test_apply_requires_jevo_service() -> None:
    with pytest.raises(RuntimeError, match="jevo service is not mounted"):
        apply(Context())


@pytest.mark.asyncio
async def test_apply_mounts_pre_execute_waterfall() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.system_one.return_value = {"achieved": {"noul": 0.95}}
    ctx._services["jev"] = jev
    apply(ctx)

    class _Agent:
        session = None

    result = await ctx.waterfall(
        "tools/pre-execute",
        {
            "name": "update_goal",
            "arguments": {"action": "complete"},
            "agent": _Agent(),
        },
        default_handler=AsyncMock(return_value={"kind": "allow"}),
    )
    assert result == {"kind": "allow"}
