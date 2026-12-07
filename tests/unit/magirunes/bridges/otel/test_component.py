"""Unit tests for OpenTelemetry bridge component and waterfalls."""

from types import SimpleNamespace

import pytest
from animas import Context
from magimoire.tools.service import ToolCallData, ToolResultData

from magirunes.bridges.otel.component import apply
from magirunes.otel.component import apply as apply_otel_service


@pytest.fixture
def ctx() -> Context:
    return Context()


@pytest.mark.asyncio
async def test_component_apply_and_session_turn_events(ctx: Context) -> None:
    await apply_otel_service(ctx)
    service = apply(ctx)
    assert service is not None
    assert ctx.get("otel") is not service
    assert ctx.get("otelTracer") is service

    # 1. Completed turn via canonical session/event turn/start + turn/end
    sess1 = SimpleNamespace(id="sess_100")
    ctx.emit(
        "session/event", sess1, SimpleNamespace(type="turn/start", payload={"turn": 1})
    )
    ctx.emit(
        "session/event",
        sess1,
        SimpleNamespace(
            type="turn/end", payload={"turn": 1, "reason": {"kind": "completed"}}
        ),
    )
    assert len(service.recorded_spans) == 1
    assert service.recorded_spans[0].attributes["magitech.session.id"] == "sess_100"
    assert service.recorded_spans[0].attributes["magitech.turn.id"] == "turn_1"
    assert service.recorded_spans[0].status == "OK"
    assert service.recorded_spans[0].duration is not None

    # 2. Failed turn via session/event turn/end with error reason
    sess2 = SimpleNamespace(id="sess_200")
    ctx.emit(
        "session/event", sess2, SimpleNamespace(type="turn/start", payload={"turn": 2})
    )
    ctx.emit(
        "session/event",
        sess2,
        SimpleNamespace(
            type="turn/end",
            payload={"turn": 2, "reason": {"kind": "error", "message": "Turn failed"}},
        ),
    )
    assert len(service.recorded_spans) == 2
    err_span = service.recorded_spans[-1]
    assert err_span.status == "ERROR"
    assert err_span.error_message == "Turn failed"
    assert err_span.duration is not None

    # 3. Orphan turn/end & unrelated event are safely ignored
    ctx.emit(
        "session/event",
        SimpleNamespace(id=""),
        SimpleNamespace(type="turn/end", payload={}),
    )
    ctx.emit("session/event", sess1, SimpleNamespace(type="user/message", payload={}))
    assert len(service.recorded_spans) == 2


@pytest.mark.asyncio
async def test_component_tools_waterfall(ctx: Context) -> None:
    service = apply(ctx)

    # 1. Tool execution success
    call_success = ToolCallData(
        call_id="call_ok", name="read_file", arguments={"path": "a.txt"}
    )
    await ctx.waterfall("tools/pre-execute", call_success, default_handler=lambda c: c)
    assert "call_ok" in service._active_spans

    ok_result = ToolResultData(
        call_id="call_ok", name="read_file", content="file data", is_error=False
    )
    await ctx.waterfall(
        "tools/post-execute", ok_result, call_success, default_handler=lambda r, c: r
    )

    assert "call_ok" not in service._active_spans
    tool_span = next(
        s for s in service.recorded_spans if s.name == "magitech.tool.execute"
    )
    assert tool_span.status == "OK"
    assert tool_span.duration is not None

    # 2. Tool execution failure
    call_err = ToolCallData(
        call_id="call_err", name="bash", arguments={"command": "false"}
    )
    await ctx.waterfall("tools/pre-execute", call_err, default_handler=lambda c: c)

    err_result = ToolResultData(
        call_id="call_err", name="bash", content="Exit 1", is_error=True
    )
    await ctx.waterfall(
        "tools/post-execute", err_result, call_err, default_handler=lambda r, c: r
    )

    err_span = next(
        s
        for s in service.recorded_spans
        if s.attributes.get("magitech.tool.call_id") == "call_err"
    )
    assert err_span.status == "ERROR"
    assert err_span.error_message == "Exit 1"

    # 3. Phase 3 pipeline dict payloads (exec_view + result dict)
    exec_view = {"callId": "call_pipe", "name": "edit_file", "arguments": {}}
    await ctx.waterfall("tools/pre-execute", exec_view, default_handler=lambda c: c)
    assert "call_pipe" in service._active_spans
    pipe_res = {"isError": True, "error": {"message": "Pipeboom"}}
    await ctx.waterfall(
        "tools/post-execute",
        exec_view,
        pipe_res,
        default_handler=lambda ev, r: {"kind": "accept"},
    )
    pipe_span = next(
        s
        for s in service.recorded_spans
        if s.attributes.get("magitech.tool.call_id") == "call_pipe"
    )
    assert pipe_span.status == "ERROR"
    assert pipe_span.error_message == "Pipeboom"

    # Non-mapping result object path
    await ctx.waterfall(
        "tools/pre-execute",
        {"callId": "call_obj", "name": "read_file"},
        default_handler=lambda c: c,
    )
    await ctx.waterfall(
        "tools/post-execute",
        {"callId": "call_obj", "name": "read_file"},
        SimpleNamespace(is_error=False, content="ok"),
        default_handler=lambda ev, r: {"kind": "accept"},
    )
