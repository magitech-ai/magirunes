"""Animas component entry point for OpenTelemetry distributed tracing."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from animas import Context
from magimoire.tools.service import ToolCallData

from magirunes.bridges.otel.tracer import OtelTracerService, SpanRecord


def _extract_tool_identity(arg: Any) -> tuple[str, str]:
    """Extract (tool_name, call_id) from either a pipeline dict or ToolCallData."""
    if isinstance(arg, Mapping):
        name = str(arg.get("name", ""))
        call_id = str(arg.get("callId") or arg.get("call_id") or "")
        return name, call_id
    return str(getattr(arg, "name", "")), str(getattr(arg, "call_id", ""))


def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> OtelTracerService:
    """Mounts OpenTelemetry distributed tracing instrumentation onto Animas context."""
    cfg = {**(config or {}), **kwargs}
    service = OtelTracerService(ctx, cfg)
    active_turns: dict[str, SpanRecord] = {}

    ctx.effect(lambda: service.clear)

    # 1. Canonical session/event turn lifecycle tracking
    def _on_session_event(session: Any, event: Any) -> None:
        session_id = str(getattr(session, "id", "") or "unknown_session")
        etype = getattr(event, "type", None)
        payload = getattr(event, "payload", None)
        turn = payload.get("turn") if isinstance(payload, Mapping) else None
        turn_id = f"turn_{turn}" if turn is not None else None
        if etype == "turn/start":
            span = service.start_turn_span(session_id=session_id, turn_id=turn_id)
            active_turns[session_id] = span
        elif etype == "turn/end":
            ended_span = active_turns.pop(session_id, None)
            if ended_span is None:
                return
            reason = payload.get("reason") if isinstance(payload, Mapping) else None
            if isinstance(reason, Mapping) and reason.get("kind") in (
                "error",
                "aborted",
            ):
                ended_span.set_error(str(reason.get("message") or reason.get("kind")))
            ended_span.end()

    # 2. Tool execution waterfall hooks (both Phase 3 pipeline dicts and Phase 2 models)
    async def _on_tools_pre_execute(
        call_data: ToolCallData | Mapping[str, Any],
        next_fn: Callable[..., Any],
    ) -> Any:
        tool_name, call_id = _extract_tool_identity(call_data)
        service.start_tool_span(tool_name, call_id)
        return await next_fn(call_data)

    async def _on_tools_post_execute(
        arg1: Any,
        arg2: Any,
        next_fn: Callable[..., Any],
    ) -> Any:
        res = await next_fn(arg1, arg2)
        if isinstance(arg1, Mapping):
            _tool_name, call_id = _extract_tool_identity(arg1)
            result_obj = arg2
        else:
            _tool_name, call_id = _extract_tool_identity(arg2)
            result_obj = res
        if isinstance(result_obj, Mapping):
            is_error = bool(result_obj.get("isError", False))
            err = result_obj.get("error")
            error_msg = (
                (
                    err.get("message")
                    if isinstance(err, Mapping)
                    else result_obj.get("content")
                )
                if is_error
                else None
            )
        else:
            is_error = bool(getattr(result_obj, "is_error", False))
            error_msg = getattr(result_obj, "content", None) if is_error else None
        service.end_tool_span(
            call_id,
            is_error=is_error,
            error_message=str(error_msg) if error_msg else None,
        )
        return res

    ctx.on("session/event", _on_session_event)
    ctx.on("tools/pre-execute", _on_tools_pre_execute)
    ctx.on("tools/post-execute", _on_tools_post_execute)

    return service
