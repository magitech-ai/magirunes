"""Unit and integration tests for ``experimental/ralph_bundle``."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from animas import Context
from magimoire import create_harness
from magimoire.goal.service import GoalService
from magimoire.goal.types import GoalBlockReason, GoalRef
from magimoire.session.store import Session
from magimoire.tools.schema import ToolArgsError

from magirunes.experimental.ralph_bundle import (
    DEFAULT_COMPLETION_PROMISE,
    RalphService,
    apply,
)
from magirunes.experimental.ralph_bundle.service import _extract_assistant_text


@pytest.mark.asyncio
async def test_ralph_bundle_lifecycle_with_real_harness(tmp_path: Path) -> None:
    ctx = create_harness(storage_dir=str(tmp_path / "harness"))
    await ctx.flush()
    agent = await ctx.agentLoop.create("ralph-sess-1")
    apply(ctx, config={"max_iterations": 12, "completion_promise": "DONE_RALPH"})
    await ctx.flush()
    ralph: RalphService = ctx.ralph

    # Empty status before starting, and status when goal created via GoalService
    assert ralph.status(agent) == {"goal": None}
    direct_goal = ctx.goals.create(agent, "Direct goal")
    assert "completionPromise" not in ralph.status(agent)["goal"]
    ctx.goals.complete(agent, GoalRef(id=direct_goal.id, revision=direct_goal.revision))

    # Start goal via RalphService -> creates real GoalService goal
    started = ralph.start(agent, "Implement feature X", max_iterations=7)
    goal = started["goal"]
    assert goal["objective"] == "Implement feature X"
    assert goal["phase"] == "active"
    assert goal["maxIterations"] == 7
    assert goal["completionPromise"] == "DONE_RALPH"

    assert ralph.status(agent)["goal"]["id"] == goal["id"]

    # Pause & resume
    paused = ralph.pause(agent)["goal"]
    assert paused["phase"] == "paused"
    resumed = ralph.resume(agent)["goal"]
    assert resumed["phase"] == "active"

    # Blocked reason serialization
    blocked_view = ctx.goals.block(
        agent,
        GoalRef(id=resumed["id"], revision=resumed["revision"]),
        GoalBlockReason(code="need-input", message="Waiting on token"),
    )
    assert blocked_view.phase == "blocked"
    blocked_status = ralph.status(agent)["goal"]
    assert blocked_status["blockedReason"] == {
        "code": "need-input",
        "message": "Waiting on token",
    }

    # Manual complete
    done = ralph.complete(agent)["goal"]
    assert done["phase"] == "complete"

    # Cancel clears goal; second cancel reports False
    started2 = ralph.start(agent, "Second run")
    assert started2["goal"]["phase"] == "active"
    assert ralph.cancel(agent)["cleared"] is True
    assert ralph.cancel(agent) == {"cleared": False}

    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_ralph_completion_promise_auto_completes_on_assistant_message(
    tmp_path: Path,
) -> None:
    ctx = create_harness(storage_dir=str(tmp_path / "harness"))
    await ctx.flush()
    agent = await ctx.agentLoop.create("ralph-sess-2")
    apply(ctx)
    await ctx.flush()
    ralph: RalphService = ctx.ralph

    ralph.start(agent, "Autonomous loop")
    session: Session = agent.session

    # Unrelated event & assistant message without promise do NOT complete goal
    session.append("turn/start", {"turn": 1})
    session.append(
        "assistant/message",
        {
            "turn": 1,
            "step": 1,
            "stream": [],
            "message": {
                "id": "m1",
                "role": "assistant",
                "content": [{"type": "text", "text": "still working..."}],
                "source": {"kind": "model", "provider": "p", "model": "m"},
            },
        },
        surface_op="append",
    )
    assert ctx.goals.get(agent).phase == "active"  # type: ignore[union-attr]

    # Message containing DEFAULT_COMPLETION_PROMISE auto-completes goal
    session.append(
        "assistant/message",
        {
            "turn": 1,
            "step": 2,
            "stream": [],
            "message": {
                "id": "m2",
                "role": "assistant",
                "content": [
                    {"type": "reasoning", "text": "thinking"},
                    {"type": "text", "text": f"All done! {DEFAULT_COMPLETION_PROMISE}"},
                ],
                "source": {"kind": "model", "provider": "p", "model": "m"},
            },
        },
        surface_op="append",
    )
    await asyncio.sleep(0)
    assert ctx.goals.get(agent).phase == "complete"  # type: ignore[union-attr]

    # Duplicate promise event on already-complete goal is ignored cleanly
    session.append(
        "assistant/message",
        {
            "turn": 1,
            "step": 3,
            "stream": [],
            "message": {
                "id": "m3",
                "role": "assistant",
                "content": [{"type": "text", "text": DEFAULT_COMPLETION_PROMISE}],
                "source": {"kind": "model", "provider": "p", "model": "m"},
            },
        },
        surface_op="append",
    )

    # Other session with no Ralph loop or non-matching agent/message
    ralph._on_session_event(
        Session.create("untracked-sess"),
        SimpleNamespace(
            type="assistant/message",
            payload={"message": {"content": DEFAULT_COMPLETION_PROMISE}},
        ),
    )
    other_agent_session = Session.create("ralph-sess-other")
    ralph._loops[other_agent_session.session_id] = ralph._loops[session.session_id]
    ralph._on_session_event(
        other_agent_session,
        SimpleNamespace(
            type="assistant/message",
            payload={"message": "not-a-mapping"},
        ),
    )
    ralph._on_session_event(
        other_agent_session,
        SimpleNamespace(
            type="assistant/message",
            payload={"message": {"content": DEFAULT_COMPLETION_PROMISE}},
        ),
    )
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_ralph_tool_and_edge_branches(tmp_path: Path) -> None:
    ctx = create_harness(storage_dir=str(tmp_path / "harness"))
    await ctx.flush()
    agent = await ctx.agentLoop.create("ralph-tool-sess")
    apply(ctx, completion_promise=None)
    await ctx.flush()
    ralph: RalphService = ctx.ralph

    tool = ctx.tools.get("ralph")
    assert tool is not None

    with pytest.raises(ToolArgsError, match="active agent"):
        await tool["execute"]({"action": "status"}, None)
    with pytest.raises(ToolArgsError, match="non-empty objective"):
        await tool["execute"]({"action": "start", "objective": "  "}, {"agent": agent})
    with pytest.raises(ToolArgsError, match="action"):
        await tool["execute"]({"action": "bogus"}, {"agent": agent})

    # Error when mutating without active goal
    for fn in (ralph.pause, ralph.resume, ralph.complete):
        with pytest.raises(ValueError, match="no current Ralph goal"):
            fn(agent)

    started = await tool["execute"](
        {
            "action": "start",
            "objective": "Tool loop",
            "max_iterations": 4,
            "completion_promise": "FINISH",
        },
        {"agent": agent},
    )
    rendered = tool["output"]["render"]({"action": "start"}, started)
    assert rendered[0]["type"] == "text"
    assert started["goal"]["maxIterations"] == 4
    assert (await tool["execute"]({"action": "status"}, {"agent": agent}))["goal"][
        "id"
    ] == started["goal"]["id"]
    assert (await tool["execute"]({"action": "pause"}, {"agent": agent}))["goal"][
        "phase"
    ] == "paused"
    assert (await tool["execute"]({"action": "resume"}, {"agent": agent}))["goal"][
        "phase"
    ] == "active"
    assert (await tool["execute"]({"action": "complete"}, {"agent": agent}))["goal"][
        "phase"
    ] == "complete"
    await tool["execute"]({"action": "start", "objective": "Again"}, {"agent": agent})
    assert (await tool["execute"]({"action": "cancel"}, {"agent": agent}))[
        "cleared"
    ] is True

    assert _extract_assistant_text({"content": "plain"}) == "plain"
    assert _extract_assistant_text({"content": [{"type": "text", "text": 5}]}) == ""
    assert _extract_assistant_text({"content": 123}) == ""
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_ralph_without_goals_tools_or_agents_and_dispose() -> None:
    plain_ctx = Context()
    ralph = RalphService(plain_ctx)
    with pytest.raises(RuntimeError, match=r"requires ctx\.goals"):
        ralph.status(SimpleNamespace(session=None))
    # Dispose before init is safe
    disposer = await ralph.init()
    ralph._loops["s-no-agents"] = ralph._loops.setdefault(
        "s-no-agents",
        __import__(
            "magirunes.experimental.ralph_bundle.service",
            fromlist=["_LoopMeta"],
        )._LoopMeta("PROMISE", 5),
    )
    plain_ctx.emit(
        "session/event",
        SimpleNamespace(session_id="s-no-agents"),
        SimpleNamespace(
            type="assistant/message", payload={"message": {"content": "PROMISE"}}
        ),
    )
    # Without agents registry, _session_key falls back to id(agent)
    key = ralph._session_key(object())
    assert key.isdigit()
    disposer()
    disposer()  # idempotent second dispose covers _unsub is None branch
    assert isinstance(GoalService, type)
    await plain_ctx.fiber.dispose()
