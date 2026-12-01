"""Live loop-detector smoke tests against the real Jev endpoint (opt-in)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from animas import Context

from mth_components.guards.jev_loop_detector.component import apply as apply_detector
from mth_components.jev_service.component import apply as apply_jev_service

pytestmark = pytest.mark.skipif(
    not os.environ.get("TYPESAFE_API_KEY"),
    reason="TYPESAFE_API_KEY not set; live loop-detector tests skipped",
)

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures.json").read_text(encoding="utf-8")
)["fixtures"]


async def _run_sequence(fixture: dict[str, Any]) -> dict[str, Any]:
    ctx = Context()
    apply_jev_service(ctx)
    await ctx.flush()
    apply_detector(ctx)
    await ctx.flush()
    agent = object()
    result: dict[str, Any] = {"kind": "accept", "content": []}
    for call in fixture["calls"]:
        result = await ctx.waterfall(
            "tools/post-execute",
            {
                "name": call["tool"],
                "arguments": call["arguments"],
                "agent": agent,
            },
            {"kind": "accept", "content": [{"type": "text", "text": call["result"]}]},
            default_handler=lambda _view, res: res,
        )
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", FIXTURES, ids=[f["id"] for f in FIXTURES])
async def test_live_loop_fixtures(fixture: dict[str, Any]) -> None:
    result = await _run_sequence(fixture)
    nudged = "additionalContexts" in result
    assert nudged is fixture["stuck"]
