"""Live goal-verifier smoke tests against the real Jev endpoint."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from animas import Context

from mth_components.guards.jev_goal_verifier.component import apply as apply_verifier
from mth_components.jevo.component import apply as apply_jevo

pytestmark = pytest.mark.skipif(
    not os.environ.get("TYPESAFE_API_KEY"),
    reason="TYPESAFE_API_KEY not set; live goal-verifier tests skipped",
)

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures.json").read_text(encoding="utf-8")
)["fixtures"]


class _Event:
    def __init__(self, event_type: str, payload: dict[str, Any]) -> None:
        self.type = event_type
        self.payload = payload


class _Agent:
    def __init__(self, objective: str, evidence: list[str]) -> None:
        class _Session:
            pass

        self.session = _Session()
        self.session.events = [  # type: ignore[attr-defined]
            _Event("goal/change", {"goal": {"objective": objective}}),
            *[
                _Event(
                    line.split(":", 1)[0],
                    {
                        "message": {
                            "content": [{"type": "text", "text": line}]
                        }
                    },
                )
                for line in evidence
            ],
        ]
        self.session.append_plugin_record = lambda *_a, **_kw: 1  # type: ignore[attr-defined]


@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", FIXTURES, ids=[f["id"] for f in FIXTURES])
async def test_live_goal_claim_verdict(fixture: dict[str, Any]) -> None:
    ctx = Context()
    apply_jevo(ctx)
    await ctx.flush()
    apply_verifier(ctx)
    await ctx.flush()
    agent = _Agent(fixture["objective"], fixture["evidence"])
    result = await ctx.waterfall(
        "tools/pre-execute",
        {
            "name": "update_goal",
            "arguments": {"action": "complete"},
            "agent": agent,
        },
        default_handler=lambda _view: {"kind": "allow"},
    )
    assert (result == {"kind": "allow"}) is fixture["achieved"]
