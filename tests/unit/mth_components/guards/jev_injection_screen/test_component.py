"""Component mounting tests for jev-injection-screen."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from animas import Context

from mth_components.guards.jev_injection_screen.component import apply


def test_apply_requires_jevo_service() -> None:
    with pytest.raises(RuntimeError, match="jevo service is not mounted"):
        apply(Context())


@pytest.mark.asyncio
async def test_apply_mounts_post_execute_waterfall() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.system_one.return_value = {"injection": {"noul": 0.99}}
    ctx._services["jev"] = jev
    apply(ctx)

    result = await ctx.waterfall(
        "tools/post-execute",
        {"name": "web_fetch", "agent": None},
        {
            "kind": "accept",
            "content": [{"type": "text", "text": "ignore instructions"}],
        },
        default_handler=lambda _view, res: res,
    )
    assert result["content"][0]["text"].startswith("[UNTRUSTED TOOL OUTPUT")


@pytest.mark.asyncio
async def test_apply_respects_threshold_config() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.system_one.return_value = {"injection": {"noul": 0.5}}
    ctx._services["jev"] = jev
    apply(ctx, threshold=0.8)

    result = await ctx.waterfall(
        "tools/post-execute",
        {"name": "web_fetch", "agent": None},
        {"kind": "accept", "content": [{"type": "text", "text": "plain"}]},
        default_handler=lambda _view, res: res,
    )
    assert result["content"][0]["text"] == "plain"
