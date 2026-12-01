"""Live compaction-relevance smoke test against the real Jev endpoint."""

from __future__ import annotations

import os
from typing import Any

import pytest
from animas import Context
from magitech_harness.compaction.service import CompactionService

from mth_components.compaction.jev_compaction_relevance.component import (
    apply as apply_relevance,
)
from mth_components.jev_service.component import apply as apply_jev_service

pytestmark = pytest.mark.skipif(
    not os.environ.get("TYPESAFE_API_KEY"),
    reason="TYPESAFE_API_KEY not set; live compaction-relevance test skipped",
)

TASK = "Fix the authentication login bug in src/auth.py so the tests pass."

IRRELEVANT = (
    "The farmers market on Saturday had unusually large tomatoes this year. "
    "Several vendors reported record sales of heirloom varieties, and the "
    "weather was pleasant. A local band played in the afternoon while visitors "
    "sampled cheese and bread from nearby stalls. The organiser said next year "
    "the event may move to the town square."
)

RELEVANT = (
    "src/auth.py: def login(user, password) compares the password hash with == "
    "instead of a constant-time check, and returns None on failure. The failing "
    "test test_login expects a ValueError when the password is wrong. Nearby "
    "code uses bcrypt.checkpw elsewhere in the same module."
)


class _Event:
    def __init__(self, seq: int, event_type: str, payload: dict[str, Any]) -> None:
        self.seq = seq
        self.type = event_type
        self.payload = payload


class _Session:
    def __init__(self, events: list[_Event]) -> None:
        self.events = events

    def surface_nodes(self) -> list[int]:
        return [e.seq for e in self.events]

    def event_at(self, seq: int) -> _Event | None:
        return next((e for e in self.events if e.seq == seq), None)

    def append(self, event_type: str, data: dict[str, Any], **kwargs: Any) -> _Event:
        event = _Event(len(self.events), event_type, data)
        self.events.append(event)
        return event

    def append_plugin_record(self, record_type: str, data: dict[str, Any]) -> int:
        return len(self.events)


def _result(seq: int, text: str) -> _Event:
    return _Event(
        seq,
        "tool/result",
        {"message": {"content": [{"type": "text", "text": text}]}},
    )


@pytest.mark.asyncio
async def test_live_relevance_prunes_only_irrelevant_result() -> None:
    ctx = Context()
    CompactionService(ctx)
    apply_jev_service(ctx)
    await ctx.flush()
    apply_relevance(ctx, min_chars=100)
    session = _Session(
        [
            _Event(
                0,
                "user/message",
                {"message": {"content": [{"type": "text", "text": TASK}]}},
            ),
            _result(1, IRRELEVANT),
            _result(2, RELEVANT),
        ]
    )
    result = await ctx.compaction.prune(session)
    assert result["pruned"] is True
    assert len(result["entries"]) == 1
    assert result["entries"][0]["originalSeq"] == 1
