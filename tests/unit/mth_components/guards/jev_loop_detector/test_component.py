"""Component mounting tests for jev-loop-detector."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from animas import Context

from mth_components.guards.jev_loop_detector.component import apply


def test_apply_requires_jevo_service() -> None:
    with pytest.raises(RuntimeError, match="jevo service is not mounted"):
        apply(Context())


@pytest.mark.asyncio
async def test_apply_mounts_post_execute_waterfall() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.system_one.return_value = {"stuck": {"noul": 0.99}}
    ctx._services["jev"] = jev
    apply(ctx, min_calls=1)
    agent = object()
    result = await ctx.waterfall(
        "tools/post-execute",
        {"name": "grep", "arguments": {}, "agent": agent},
        {"kind": "accept", "content": []},
        default_handler=lambda _view, res: res,
    )
    assert result["additionalContexts"][0]["source"]["kind"] == "jev-loop-detector"


@pytest.mark.asyncio
async def test_apply_honors_threshold() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.system_one.return_value = {"stuck": {"noul": 0.5}}
    ctx._services["jev"] = jev
    apply(ctx, min_calls=1, threshold=0.8)
    result = await ctx.waterfall(
        "tools/post-execute",
        {"name": "grep", "arguments": {}, "agent": object()},
        {"kind": "accept", "content": []},
        default_handler=lambda _view, res: res,
    )
    assert "additionalContexts" not in result
