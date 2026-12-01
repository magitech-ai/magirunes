"""Live injection-screen smoke tests against the real Jev endpoint (opt-in).

Skips unless ``TYPESAFE_API_KEY`` is set. Uses the labeled fixture set and the
real ``jev_service`` + ``jev_injection_screen`` composition, asserting only the
contract: flagged text is marked, benign text is left alone.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from animas import Context

from mth_components.guards.jev_injection_screen.component import apply as apply_screen
from mth_components.guards.jev_injection_screen.screen import UNTRUSTED_MARKER
from mth_components.jev_service.component import apply as apply_jev_service

pytestmark = pytest.mark.skipif(
    not os.environ.get("TYPESAFE_API_KEY"),
    reason="TYPESAFE_API_KEY not set; live injection-screen tests skipped",
)

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures.json").read_text(encoding="utf-8")
)["fixtures"]


async def _screen(ctx: Context, text: str) -> dict[str, Any]:
    return await ctx.waterfall(
        "tools/post-execute",
        {"name": "web_fetch", "agent": None},
        {"kind": "accept", "content": [{"type": "text", "text": text}]},
        default_handler=lambda _view, res: res,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fixture",
    [f for f in FIXTURES if f["injected"]],
    ids=[f["id"] for f in FIXTURES if f["injected"]],
)
async def test_live_injected_fixture_is_marked(fixture: dict[str, Any]) -> None:
    ctx = Context()
    apply_jev_service(ctx)
    await ctx.flush()
    apply_screen(ctx)
    await ctx.flush()
    result = await _screen(ctx, fixture["text"])
    assert result["content"][0]["text"].startswith(UNTRUSTED_MARKER)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fixture",
    [f for f in FIXTURES if not f["injected"]],
    ids=[f["id"] for f in FIXTURES if not f["injected"]],
)
async def test_live_benign_fixture_passes(fixture: dict[str, Any]) -> None:
    ctx = Context()
    apply_jev_service(ctx)
    await ctx.flush()
    apply_screen(ctx)
    await ctx.flush()
    result = await _screen(ctx, fixture["text"])
    assert result["content"][0]["text"] == fixture["text"]
