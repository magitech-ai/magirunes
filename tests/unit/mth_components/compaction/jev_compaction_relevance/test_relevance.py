"""Unit tests for the Jev compaction relevance pruner."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from animas import Context

from mth_components.compaction.jev_compaction_relevance.relevance import (
    PRUNE_MARKER,
    RelevancePruner,
    task_of,
    text_of,
)


class _Event:
    def __init__(self, seq: int, event_type: str, payload: dict[str, Any]) -> None:
        self.seq = seq
        self.type = event_type
        self.payload = payload


class _Session:
    def __init__(self, events: list[_Event]) -> None:
        self.events = events
        self.appended: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        self.plugin_records: list[tuple[str, dict[str, Any]]] = []

    def surface_nodes(self) -> list[int]:
        return [e.seq for e in self.events]

    def event_at(self, seq: int) -> _Event | None:
        return next((e for e in self.events if e.seq == seq), None)

    def append(self, event_type: str, data: dict[str, Any], **kwargs: Any) -> _Event:
        event = _Event(len(self.events), event_type, data)
        self.events.append(event)
        self.appended.append((event_type, data, kwargs))
        return event

    def append_plugin_record(self, record_type: str, data: dict[str, Any]) -> int:
        self.plugin_records.append((record_type, data))
        return len(self.plugin_records)


@pytest.fixture
def ctx() -> Context:
    return Context()


def _result(seq: int, text: str) -> _Event:
    return _Event(
        seq,
        "tool/result",
        {"message": {"content": [{"type": "text", "text": text}]}},
    )


def _jev(score: float, confidence: float = 0.9) -> AsyncMock:
    jev = AsyncMock()
    jev.system_one.return_value = {
        "relevance": {"score": score, "confidence": confidence}
    }
    return jev


def test_text_of_and_task_of() -> None:
    assert text_of([{"type": "text", "text": "hi"}]) == "hi"
    assert text_of([{"type": "image", "url": "u"}]) == ""
    assert text_of("plain") == ""
    session = _Session([])
    assert task_of(session) == "the agent's current task"
    session.events.append(
        _Event(
            0,
            "user/message",
            {"message": {"content": [{"type": "text", "text": "Fix login"}]}},
        )
    )
    assert task_of(session) == "Fix login"
    session.events.append(_Event(1, "user/message", {"message": {"content": []}}))
    assert task_of(session) == "Fix login"


@pytest.mark.asyncio
async def test_no_candidates_skips_jev(ctx: Context) -> None:
    jev = _jev(0.0)
    ctx._services["jev"] = jev
    session = _Session([_Event(0, "tool/call", {})])
    result = await RelevancePruner(ctx).prune_session(session)
    assert result == {"pruned": False, "entries": [], "charsRemoved": 0}
    jev.system_one.assert_not_awaited()


@pytest.mark.asyncio
async def test_skips_non_mapping_message_and_small_text(ctx: Context) -> None:
    jev = _jev(0.0)
    ctx._services["jev"] = jev
    session = _Session(
        [
            _Event(0, "tool/result", {"message": "nope"}),
            _result(1, "short"),
        ]
    )
    result = await RelevancePruner(ctx).prune_session(session)
    assert result["pruned"] is False
    jev.system_one.assert_not_awaited()


@pytest.mark.asyncio
async def test_prunes_low_relevance_result(ctx: Context) -> None:
    jev = _jev(0.2)
    ctx._services["jev"] = jev
    session = _Session([_result(0, "x" * 100)])
    result = await RelevancePruner(ctx, min_chars=10).prune_session(session)
    assert result["pruned"] is True
    assert len(result["entries"]) == 1
    assert result["entries"][0]["charsAfter"] == len(PRUNE_MARKER)
    assert result["charsRemoved"] == 100 - len(PRUNE_MARKER)
    types = [entry[0] for entry in session.appended]
    assert types == ["compaction/prune", "tool/result"]
    replace_kwargs = session.appended[1][2]
    assert replace_kwargs["surface_op"]["startSeq"] == 0
    assert replace_kwargs["source_event_seqs"] == [0]


@pytest.mark.asyncio
async def test_keeps_relevant_and_low_confidence_results(ctx: Context) -> None:
    jev = _jev(1.8)
    ctx._services["jev"] = jev
    session = _Session([_result(0, "x" * 100), _result(1, "y" * 100)])
    assert (await RelevancePruner(ctx, min_chars=10).prune_session(session))[
        "pruned"
    ] is False
    jev.system_one.return_value = {"relevance": {"score": 0.1, "confidence": 0.2}}
    assert (await RelevancePruner(ctx, min_chars=10).prune_session(session))[
        "pruned"
    ] is False


@pytest.mark.asyncio
async def test_jev_failure_leaves_result_untouched(ctx: Context) -> None:
    jev = _jev(0.1)
    jev.system_one.side_effect = RuntimeError("down")
    ctx._services["jev"] = jev
    session = _Session([_result(0, "x" * 100)])
    result = await RelevancePruner(ctx, min_chars=10).prune_session(session)
    assert result["pruned"] is False
    assert session.appended == []


@pytest.mark.asyncio
async def test_candidate_cap_and_audit_source(ctx: Context) -> None:
    jev = _jev(1.8)
    ctx._services["jev"] = jev
    session = _Session([_result(i, "x" * 100) for i in range(5)])
    await RelevancePruner(ctx, min_chars=10, max_candidates=2).prune_session(session)
    assert jev.system_one.await_count == 2
    assert jev.system_one.await_args.kwargs["source"] == "jev-compaction-relevance"


@pytest.mark.asyncio
async def test_event_at_missing_seq(ctx: Context) -> None:
    session = _Session([])
    pruner = RelevancePruner(ctx)
    assert session.event_at(0) is None
    assert pruner.ctx is ctx
