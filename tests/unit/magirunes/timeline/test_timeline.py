"""Tests for TimelineService, TIMELINE_PROJECTION, and timeline tools."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from animas import Context
from magimoire import create_harness
from magimoire.session.events import SessionEvent, ToolCallData
from magimoire.session.projection_registry import SessionProjectionRegistry

from magirunes.timeline import (
    TIMELINE_ANNOTATION_RECORD_TYPE,
    TIMELINE_PROJECTION,
    TimelineService,
    apply,
    validate_timeline_state,
    validate_timeline_view,
)
from magirunes.timeline.projection import _apply_todo_or_annotation


@pytest.mark.asyncio
async def test_timeline_projection_and_annotations(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="sessionProjections"):
        TimelineService(Context())

    ctx = create_harness(storage_dir=tmp_path / "sessions")
    await ctx.flush()
    await apply(ctx)
    await ctx.flush()

    svc: TimelineService = ctx.timeline
    assert TIMELINE_PROJECTION.key == "timeline"

    handle = await ctx.agents.create({"sessionId": "tl-1"})
    session = handle["agent"].session
    try:
        assert svc.view(session)["trees"] == []

        session.append("turn/start", {"turn": 1})
        session.append("turn/start", {"turn": True})
        session.append("tool/call", {"callId": "c1", "name": "bash"})
        session.append(
            "tool/result",
            {
                "turn": 1,
                "step": 1,
                "message": {
                    "id": "tr1",
                    "role": "tool",
                    "toolCallId": "c1",
                    "isError": True,
                    "source": {"kind": "tool", "callId": "c1"},
                    "content": [{"type": "text", "text": "err"}],
                },
            },
            surface_op="append",
        )
        session.append("subagent/descriptor", {"agentId": "sub-1", "role": "research"})
        session.append("subagent/end", {"agentId": "sub-1", "status": "ok"})
        session.append(
            "team/task",
            {"taskId": "tt-1", "subject": "Audit", "status": "in_progress"},
        )
        session.append(
            "team/task",
            {
                "taskId": "tt-2",
                "parent": "tt-1",
                "subject": "Subaudit",
                "status": "pending",
            },
        )
        session.append(
            "todo/write",
            {
                "items": [
                    "not-a-mapping",
                    {"id": "td-1", "content": "Ship P1", "status": "completed"},
                ]
            },
        )
        session.append("turn/end", {"turn": 1})
        with pytest.raises(ValueError, match="non-empty"):
            svc.annotate(session, "   ")
        note = svc.annotate(session, "Look here", task_id="tt-1")
        assert note["taskId"] == "tt-1"
        session.append_plugin_record(TIMELINE_ANNOTATION_RECORD_TYPE, {"text": ""})

        view = svc.view(session)
        tasks = {t["id"]: t for t in view["trees"][0]["tasks"]}
        assert tasks["turn-1"]["status"] == "completed"
        assert tasks["tool:c1"]["status"] == "failed"
        assert tasks["subagent:sub-1"]["status"] == "completed"
        assert tasks["team:tt-2"]["parent"] == "team:tt-1"
        assert tasks["todo:td-1"]["status"] == "completed"
        assert len(view["annotations"]) == 1

        validated_state = validate_timeline_state(svc._handle.state_of(session))
        assert validated_state["active_tree_id"] == "session"
        validated_view = validate_timeline_view(
            {
                "activeTreeId": view["activeTreeId"],
                "trees": view["trees"],
                "annotations": view["annotations"],
            }
        )
        assert validated_view["activeTreeId"] == "session"
    finally:
        await handle["dispose"]()
    svc.dispose()


def test_timeline_edge_events_and_no_tools() -> None:
    bare_ctx = Context()
    bare_ctx.use(SessionProjectionRegistry)
    bare_tl = TimelineService(bare_ctx)
    assert bare_tl is not None
    defn = TIMELINE_PROJECTION
    state = defn.init([], 0)

    for seq, (ev_type, payload) in enumerate(
        [
            ("turn/start", {"turn": 1}),
            ("tool/call", {"callId": "", "name": 1}),
            (
                "tool/result",
                {
                    "message": {
                        "id": "tr-orphan",
                        "role": "tool",
                        "toolCallId": "missing-id",
                        "isError": False,
                    }
                },
            ),
            ("tool/result", {"message": "not-dict"}),
            ("subagent/descriptor", {"agentId": 123}),
            ("subagent/end", {"agentId": "never-spawned", "status": "error"}),
            ("team/task", {"taskId": 999}),
            ("team/task", {"taskId": "tt-1", "subject": "Audit", "status": "pending"}),
            (
                "team/task",
                {"taskId": "tt-1", "subject": "Audit", "status": "completed"},
            ),
            ("todo/write", {"items": "bad"}),
            ("turn/end", {"turn": 1}),
            ("other/ignored", {}),
        ]
    ):
        state = defn.apply(
            state,
            SessionEvent(
                id=f"e-{seq}", session_id="s", type=ev_type, seq=seq, payload=payload
            ),
        )
    assert state["tasks"]["team:tt-1"]["status"] == "completed"

    same = _apply_todo_or_annotation(
        state,
        SessionEvent(id="e-fall", session_id="s", type="unrelated", seq=99, payload={}),
    )
    assert same is state


@pytest.mark.asyncio
async def test_timeline_tools_execution(tmp_path: Path) -> None:
    ctx = create_harness(storage_dir=tmp_path / "sessions2")
    await ctx.flush()
    await apply(ctx)
    await ctx.flush()

    handle = await ctx.agents.create({"sessionId": "tl-2"})
    session = handle["agent"].session
    try:
        no_sess_read = await ctx.tools.execute(
            ToolCallData(call_id="t0", name="timeline_tree", arguments={}),
            session=None,
        )
        assert no_sess_read.is_error is True
        no_sess_ann = await ctx.tools.execute(
            ToolCallData(
                call_id="t1", name="timeline_annotate", arguments={"text": "x"}
            ),
            session=None,
        )
        assert no_sess_ann.is_error is True
        bad_text = await ctx.tools.execute(
            ToolCallData(
                call_id="t2", name="timeline_annotate", arguments={"text": " "}
            ),
            session=session,
        )
        assert bad_text.is_error is True

        tool_note = await ctx.tools.execute(
            ToolCallData(
                call_id="t3",
                name="timeline_annotate",
                arguments={"text": "From tool", "taskId": "turn-1"},
            ),
            session=session,
        )
        assert tool_note.is_error is False
        assert json.loads(tool_note.content)["text"] == "From tool"

        tool_view = await ctx.tools.execute(
            ToolCallData(call_id="t4", name="timeline_tree", arguments={}),
            session=session,
        )
        assert tool_view.is_error is False
        view = json.loads(tool_view.content)
        assert len(view["annotations"]) == 1
        assert len(view["trees"]) == 1
    finally:
        await handle["dispose"]()
