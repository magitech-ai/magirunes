"""Component mounting tests for jev-safety-gate."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from animas import Context

from mth_components.guards.jev_safety_gate.component import apply
from mth_components.jev_service.service import JevAnswer


def test_apply_requires_jev_service() -> None:
    with pytest.raises(RuntimeError, match="jev service is not mounted"):
        apply(Context())


@pytest.mark.asyncio
async def test_apply_mounts_pre_execute_waterfall() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.choice.return_value = JevAnswer("run", 0.9, {})
    ctx._services["jev"] = jev
    apply(ctx, confidence_threshold=0.5)

    next_fn = AsyncMock(return_value="ok")
    result = await ctx.waterfall(
        "tools/pre-execute",
        {"name": "read_file", "arguments": {}},
        default_handler=next_fn,
    )
    assert result == "ok"


@pytest.mark.asyncio
async def test_apply_honors_custom_threshold() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.choice.return_value = JevAnswer("run", 0.45, {})
    ctx._services["jev"] = jev
    apply(ctx, confidence_threshold=0.5)
    result = await ctx.waterfall(
        "tools/pre-execute",
        {"name": "bash", "arguments": {}},
        default_handler=AsyncMock(return_value="ok"),
    )
    assert result["kind"] == "ask"
