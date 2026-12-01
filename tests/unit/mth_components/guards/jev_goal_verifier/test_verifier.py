"""Unit tests for the Jev goal done-claim verifier."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from animas import Context

from mth_components.guards.jev_goal_verifier.verifier import (
    GoalVerifier,
    evidence_of,
    objective_of,
    text_of,
)

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures.json").read_text(encoding="utf-8")
)["fixtures"]


class _Event:
    def __init__(self, event_type: str, payload: dict[str, Any]) -> None:
        self.type = event_type
        self.payload = payload


class _Agent:
    def __init__(self, events: list[_Event]) -> None:
        class _Session:
            pass

        self.session = _Session()
        self.session.events = events  # type: ignore[attr-defined]


@pytest.fixture
def ctx() -> Context:
    return Context()


def _jev(probability: float) -> AsyncMock:
    jev = AsyncMock()
    jev.system_one.return_value = {"achieved": {"noul": probability}}
    return jev


def _view(agent: Any, action: str = "complete") -> dict[str, Any]:
    return {
        "name": "update_goal",
        "arguments": {"action": action},
        "agent": agent,
    }


async def _verify(verifier: GoalVerifier, agent: Any, action: str = "complete") -> Any:
    next_fn = AsyncMock(return_value={"kind": "allow"})
    return await verifier.pre_execute(_view(agent, action), next_fn)


def test_text_of() -> None:
    assert text_of([{"type": "text", "text": "hi"}]) == "hi"
    assert text_of([{"type": "image", "url": "u"}]) == ""
    assert text_of("plain") == ""


def test_objective_fallbacks() -> None:
    agent = _Agent([])
    assert objective_of(agent, Context()) == "the agent's stated objective"
    agent = _Agent(
        [
            _Event("goal/change", {"goal": {"objective": "Ship the fix"}}),
            _Event("goal/change", {"goal": "not a mapping"}),
        ]
    )
    assert objective_of(agent, Context()) == "Ship the fix"


def test_objective_from_goal_service() -> None:
    ctx = Context()
    goal = Mock()
    goal.get.return_value = type("View", (), {"objective": "From service"})()
    ctx._services["goal"] = goal
    agent = _Agent([])
    assert objective_of(agent, ctx) == "From service"

    goal.get.return_value = type("View", (), {"objective": ""})()
    assert objective_of(agent, ctx) == "the agent's stated objective"

    goal.get.side_effect = RuntimeError("unavailable")
    agent = _Agent([_Event("goal/change", {"goal": {"objective": "From events"}})])
    assert objective_of(agent, ctx) == "From events"


def test_evidence_of_limits_and_filters() -> None:
    events = [
        _Event(
            "assistant/message",
            {"message": {"content": [{"type": "text", "text": "a"}]}},
        ),
        _Event(
            "tool/result", {"message": {"content": [{"type": "text", "text": "b"}]}}
        ),
        _Event("goal/change", {"goal": {"objective": "x"}}),
        _Event(
            "user/message", {"message": {"content": [{"type": "text", "text": "c"}]}}
        ),
        _Event("assistant/message", {"message": {"content": []}}),
    ]
    agent = _Agent(events)
    assert evidence_of(agent, 10) == [
        "assistant/message: a",
        "tool/result: b",
        "user/message: c",
    ]
    assert len(evidence_of(agent, 2)) == 2


@pytest.mark.asyncio
async def test_non_goal_calls_pass_through(ctx: Context) -> None:
    jev = _jev(0.0)
    ctx._services["jev"] = jev
    verifier = GoalVerifier(ctx)
    next_fn = AsyncMock(return_value="ok")
    result = await verifier.pre_execute({"name": "bash", "arguments": {}}, next_fn)
    assert result == "ok"
    await verifier.pre_execute(
        {"name": "update_goal", "arguments": {"action": "pause"}}, next_fn
    )
    jev.system_one.assert_not_awaited()


@pytest.mark.asyncio
async def test_agentless_claim_asks(ctx: Context) -> None:
    ctx._services["jev"] = _jev(0.9)
    result = await GoalVerifier(ctx).pre_execute(
        {"name": "update_goal", "arguments": {"action": "complete"}}, AsyncMock()
    )
    assert result["kind"] == "ask"


@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", FIXTURES, ids=[f["id"] for f in FIXTURES])
async def test_labeled_fixtures(ctx: Context, fixture: dict[str, Any]) -> None:
    jev = _jev(0.93 if fixture["achieved"] else 0.02)
    ctx._services["jev"] = jev
    agent = _Agent(
        [
            _Event(
                "goal/change",
                {"goal": {"objective": fixture["objective"]}},
            ),
            *[
                _Event(
                    line.split(":", 1)[0],
                    {"message": {"content": [{"type": "text", "text": line}]}},
                )
                for line in fixture["evidence"]
            ],
        ]
    )
    result = await _verify(GoalVerifier(ctx), agent)
    assert (result == {"kind": "allow"}) is fixture["achieved"]


@pytest.mark.asyncio
async def test_jev_failure_asks(ctx: Context) -> None:
    jev = _jev(0.0)
    jev.system_one.side_effect = RuntimeError("down")
    ctx._services["jev"] = jev
    result = await _verify(GoalVerifier(ctx), _Agent([]))
    assert result["reason"] == "jev goal verifier unavailable"


@pytest.mark.asyncio
async def test_passes_session_source_and_threshold(ctx: Context) -> None:
    jev = _jev(0.5)
    ctx._services["jev"] = jev
    agent = _Agent([])
    result = await _verify(GoalVerifier(ctx, threshold=0.7), agent)
    assert result["kind"] == "ask"
    assert jev.system_one.await_args.kwargs["source"] == "jev-goal-verifier"
    assert jev.system_one.await_args.kwargs["session"] is agent.session
