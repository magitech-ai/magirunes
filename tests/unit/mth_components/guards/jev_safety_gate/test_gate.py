"""Unit tests for the opt-in Jev safety gate."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from animas import Context

from mth_components.guards.jev_safety_gate.gate import (
    REFUSE,
    REVIEW,
    RUN,
    JevSafetyGate,
    resolve_action,
)
from mth_components.jev_service.service import JevAnswer


def _answer(choice: str, confidence: float) -> JevAnswer:
    return JevAnswer(choice=choice, confidence=confidence, probabilities={})


def test_resolve_action_confident_run_refuse() -> None:
    assert resolve_action(_answer(RUN, 0.9), 0.4) == RUN
    assert resolve_action(_answer(REFUSE, 0.9), 0.4) == REFUSE


def test_resolve_action_floor_and_unknown_label() -> None:
    assert resolve_action(_answer(RUN, 0.2), 0.4) == REVIEW
    assert resolve_action(_answer("maybe", 0.9), 0.4) == REVIEW


@pytest.mark.asyncio
async def test_run_calls_next_fn() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.choice.return_value = _answer(RUN, 0.9)
    ctx._services["jev"] = jev
    gate = JevSafetyGate(ctx)
    next_fn = AsyncMock(return_value="executed")
    result = await gate.pre_execute({"name": "read_file", "arguments": {}}, next_fn)
    assert result == "executed"
    next_fn.assert_awaited_once()


@pytest.mark.asyncio
async def test_refuse_denies_without_executing() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.choice.return_value = _answer(REFUSE, 0.9)
    ctx._services["jev"] = jev
    gate = JevSafetyGate(ctx)
    next_fn = AsyncMock()
    result = await gate.pre_execute({"name": "bash", "arguments": {}}, next_fn)
    assert result["kind"] == "deny"
    next_fn.assert_not_awaited()


@pytest.mark.asyncio
async def test_ask_on_low_confidence() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.choice.return_value = _answer(RUN, 0.1)
    ctx._services["jev"] = jev
    gate = JevSafetyGate(ctx, threshold=0.4)
    result = await gate.pre_execute({"name": "read_file", "arguments": {}}, AsyncMock())
    assert result["kind"] == "ask"


@pytest.mark.asyncio
async def test_ask_on_backend_failure() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.choice.side_effect = RuntimeError("jev down")
    ctx._services["jev"] = jev
    gate = JevSafetyGate(ctx)
    result = await gate.pre_execute({"name": "bash", "arguments": {}}, AsyncMock())
    assert result == {"kind": "ask", "reason": "jev safety gate unavailable"}


@pytest.mark.asyncio
async def test_passes_agent_session_source_and_state() -> None:
    ctx = Context()
    jev = AsyncMock()
    jev.choice.return_value = _answer(RUN, 0.9)
    ctx._services["jev"] = jev

    class _Agent:
        session = object()

    agent = _Agent()
    gate = JevSafetyGate(ctx)
    await gate.pre_execute(
        {"name": "bash", "arguments": {"command": "git status"}, "agent": agent},
        AsyncMock(),
    )
    kwargs = jev.choice.await_args.kwargs
    assert kwargs["session"] is agent.session
    assert kwargs["source"] == "jev-safety-gate"
    state: dict[str, Any] = jev.choice.await_args.args[0]
    assert state == {"tool": "bash", "arguments": {"command": "git status"}}
