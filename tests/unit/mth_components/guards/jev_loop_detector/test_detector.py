"""Unit tests for the Jev loop detector and its labeled fixture set."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from animas import Context

from mth_components.guards.jev_loop_detector.detector import (
    LoopDetector,
    summarize_content,
)

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures.json").read_text(encoding="utf-8")
)["fixtures"]


@pytest.fixture
def ctx() -> Context:
    return Context()


def _jev(probability: float) -> AsyncMock:
    jev = AsyncMock()
    jev.system_one.return_value = {"stuck": {"type": "noul", "noul": probability}}
    return jev


def _agent() -> Any:
    return object()


async def _call(
    detector: LoopDetector, agent: Any, name: str, args: dict[str, Any]
) -> Any:
    next_fn = AsyncMock(
        return_value={"kind": "accept", "content": [{"type": "text", "text": "ok"}]}
    )
    return await detector.post_execute(
        {"name": name, "arguments": args, "agent": agent}, {}, next_fn
    )


def test_summarize_content() -> None:
    assert summarize_content([{"type": "text", "text": "hi"}]) == "hi"
    assert summarize_content([{"type": "image", "url": "u"}]) == ""
    assert summarize_content("plain") == ""
    long = summarize_content([{"type": "text", "text": "x" * 600}])
    assert len(long) == 500


@pytest.mark.asyncio
async def test_legacy_and_agentless_paths_pass_through(ctx: Context) -> None:
    detector = LoopDetector(ctx)
    next_fn = AsyncMock(return_value="raw")
    assert await detector.post_execute("raw", {}, next_fn) == "raw"
    assert (
        await detector.post_execute({"name": "x"}, {}, AsyncMock(return_value=None))
        is None
    )
    no_agent = {"name": "x", "arguments": {}}
    assert await detector.post_execute(
        no_agent, {}, AsyncMock(return_value={"kind": "accept"})
    ) == {"kind": "accept"}


@pytest.mark.asyncio
async def test_no_jev_call_before_min_calls(ctx: Context) -> None:
    jev = _jev(0.99)
    ctx._services["jev"] = jev
    detector = LoopDetector(ctx)
    await _call(detector, _agent(), "grep", {})
    await _call(detector, _agent(), "grep", {})
    jev.system_one.assert_not_awaited()


@pytest.mark.asyncio
async def test_stuck_adds_context_and_preserves_existing(ctx: Context) -> None:
    jev = _jev(0.95)
    ctx._services["jev"] = jev
    detector = LoopDetector(ctx)
    agent = _agent()
    for fixture_call in FIXTURES[1]["calls"]:
        result = await _call(
            detector, agent, fixture_call["tool"], fixture_call["arguments"]
        )
    contexts = result["additionalContexts"]
    assert len(contexts) == 1
    assert contexts[0]["source"]["kind"] == "jev-loop-detector"
    assert result["kind"] == "accept"


@pytest.mark.asyncio
async def test_progress_does_not_nudge(ctx: Context) -> None:
    jev = _jev(0.1)
    ctx._services["jev"] = jev
    detector = LoopDetector(ctx)
    agent = _agent()
    for fixture_call in FIXTURES[0]["calls"]:
        result = await _call(
            detector, agent, fixture_call["tool"], fixture_call["arguments"]
        )
    assert "additionalContexts" not in result


@pytest.mark.asyncio
async def test_jev_failure_fails_open(ctx: Context) -> None:
    jev = _jev(0.0)
    jev.system_one.side_effect = RuntimeError("down")
    ctx._services["jev"] = jev
    detector = LoopDetector(ctx)
    agent = _agent()
    for _ in range(3):
        result = await _call(detector, agent, "grep", {})
    assert "additionalContexts" not in result


@pytest.mark.asyncio
async def test_window_bounds_history(ctx: Context) -> None:
    jev = _jev(0.1)
    ctx._services["jev"] = jev
    detector = LoopDetector(ctx, window=2, min_calls=1)
    agent = _agent()
    for i in range(4):
        await _call(detector, agent, "grep", {"i": i})
    state = jev.system_one.await_args.args[0]
    assert len(state["recent_calls"]) == 2


@pytest.mark.asyncio
async def test_passes_session_and_source(ctx: Context) -> None:
    class _Session:
        pass

    class _Agent:
        session = _Session()

    jev = _jev(0.1)
    ctx._services["jev"] = jev
    detector = LoopDetector(ctx)
    agent = _Agent()
    for _ in range(3):
        await _call(detector, agent, "grep", {})
    kwargs = jev.system_one.await_args.kwargs
    assert kwargs["session"] is agent.session
    assert kwargs["source"] == "jev-loop-detector"
