"""Tests for the tool_use_reason guard component (D-030)."""

from __future__ import annotations

import asyncio
import copy
import json
from types import SimpleNamespace
from typing import Any

import pytest
from animas import Context

from magimoire.agent.cancellation import AbortSignal
from magimoire.session.events import ToolCallData
from magimoire.session.store import Session
from magimoire.system_prompt.service import SystemPromptService
from magimoire.tools.native_executor import apply as apply_native_executor
from magimoire.tools.pipeline import execute_tool_batch
from magimoire.tools.schema import define_tool
from magimoire.tools.service import ToolsService
from magirunes.guards.tool_use_reason.component import NUDGE, apply


class _StubTools:
    """Minimal tools-service stand-in exposing crafted definitions."""

    def __init__(self, definitions: list[Any]) -> None:
        self._definitions = definitions

    def definitions(self) -> list[Any]:
        return self._definitions


def _stub_ctx(definitions: list[Any]) -> Context:
    ctx = Context()
    ctx._services["tools"] = _StubTools(definitions)  # noqa: SLF001 - test seam
    return ctx


def test_apply_requires_tools_service() -> None:
    with pytest.raises(RuntimeError, match="tools service is not mounted"):
        apply(Context())


def test_inject_crafted_definition_shapes() -> None:
    """Sweep skips non-object/already-injected shapes; dispose restores originals."""
    untouched_params = {"type": "object", "properties": {"tool_use_reason": {}}}
    crafted: list[Any] = [
        "not-a-dict",
        {"parameters": "nope"},
        {"parameters": {"type": "string", "properties": {}}},
        {"parameters": {"type": "object"}},
        {"parameters": {"type": "object", "properties": []}},
        {"parameters": untouched_params},
        {
            "parameters": {
                "type": "object",
                "properties": {"a": {}},
                "required": ["tool_use_reason"],
            }
        },
        {"parameters": {"type": "object", "properties": {"a": {}}}},
        {
            "parameters": {
                "type": "object",
                "properties": {"a": {}},
                "required": "a",
            }
        },
        {
            "parameters": {
                "type": "object",
                "properties": {"a": {}},
                "required": [],
            }
        },
    ]
    originals = [
        copy.deepcopy(d["parameters"]) if isinstance(d, dict) else d for d in crafted
    ]
    ctx = _stub_ctx(crafted)
    dispose = apply(ctx)

    already_required = crafted[6]["parameters"]
    assert "tool_use_reason" in already_required["properties"]
    assert already_required["required"] == ["tool_use_reason"]

    no_required = crafted[7]["parameters"]
    assert no_required["required"] == ["tool_use_reason"]

    odd_required = crafted[8]["parameters"]
    assert "tool_use_reason" in odd_required["properties"]
    assert odd_required["required"] == "a"

    appended = crafted[9]["parameters"]
    assert appended["required"] == ["tool_use_reason"]

    for index in (4, 5):
        assert crafted[index]["parameters"] is untouched_params or index == 4
    assert crafted[5]["parameters"] is untouched_params

    dispose()
    # Skipped shapes untouched; injected shapes restored to the original objects.
    for index, original in enumerate(originals):
        entry = crafted[index]
        if isinstance(entry, dict) and isinstance(entry.get("parameters"), dict):
            assert entry["parameters"] == original
    assert crafted[5]["parameters"] is untouched_params
    # Disposing twice is safe (animas disposers are idempotent).
    dispose()


@pytest.mark.asyncio
async def test_manual_waterfall_shapes() -> None:
    """Pre/post handlers cover both dispatch payload shapes and oddballs."""
    ctx = _stub_ctx([])
    dispose = apply(ctx)

    # Path A pre: exec_view dict is stripped and annotated.
    view: dict[str, Any] = {
        "callId": "m1",
        "name": "echo",
        "arguments": {"text": "x", "tool_use_reason": "manual reason"},
    }
    out = await ctx.waterfall(
        "tools/pre-execute", view, default_handler=lambda e=None: {"kind": "allow"}
    )
    assert out == {"kind": "allow"}
    assert dict(view["arguments"]) == {"text": "x"}
    assert view["toolUseReason"] == "manual reason"

    # Path A post with a reason present: decision passes through untouched.
    decision = await ctx.waterfall(
        "tools/post-execute",
        view,
        {"isError": False},
        default_handler=lambda a=None, b=None: {"kind": "accept"},
    )
    assert decision == {"kind": "accept"}

    # Path A post with missing reason but a non-dict decision: unchanged.
    bare_view = {"callId": "z", "name": "echo"}
    bare_out = await ctx.waterfall(
        "tools/post-execute",
        bare_view,
        {"isError": False},
        default_handler=lambda a=None, b=None: "ok",
    )
    assert bare_out == "ok"

    # Unrelated pre payload: passed through untouched.
    unrelated = {"name": "echo"}
    out_unrelated = await ctx.waterfall(
        "tools/pre-execute", unrelated, default_handler=lambda e=None: {"kind": "allow"}
    )
    assert out_unrelated == {"kind": "allow"}
    assert unrelated == {"name": "echo"}

    # Path B pre: attribute payload stripped in place.
    call = SimpleNamespace(
        call_id="p1", arguments={"text": "a", "tool_use_reason": "path b"}
    )
    await ctx.waterfall(
        "tools/pre-execute", call, default_handler=lambda p=None: p
    )
    assert call.arguments == {"text": "a"}

    # Path B post with reason present: result unchanged.
    ok_result = SimpleNamespace(content="ok")
    out_b = await ctx.waterfall(
        "tools/post-execute",
        ok_result,
        SimpleNamespace(call_id="p1"),
        default_handler=lambda res=None, *a: res,
    )
    assert out_b.content == "ok"

    # Path B post, missing reason, object result: nudge appended to content.
    missing_result = SimpleNamespace(content="out")
    out_m = await ctx.waterfall(
        "tools/post-execute",
        missing_result,
        SimpleNamespace(call_id="unknown"),
        default_handler=lambda res=None, *a: res,
    )
    assert out_m.content == f"out\n{NUDGE}"

    # Path B post, missing reason, plain-string result: nudge appended.
    out_s = await ctx.waterfall(
        "tools/post-execute",
        "raw",
        SimpleNamespace(call_id="unknown-2"),
        default_handler=lambda res=None, *a: res,
    )
    assert out_s == f"raw\n{NUDGE}"

    # Path B post, missing reason, result without string content: unchanged.
    odd_result = SimpleNamespace(content=None)
    out_o = await ctx.waterfall(
        "tools/post-execute",
        odd_result,
        SimpleNamespace(call_id="unknown-3"),
        default_handler=lambda res=None, *a: res,
    )
    assert out_o.content is None

    dispose()


# ---------------------------------------------------------------------------
# Integration through the real pipeline / single-call dispatch
# ---------------------------------------------------------------------------


def _echo_tool(name: str = "echo") -> Any:
    return define_tool(
        {
            "name": name,
            "description": f"{name} tool",
            "parameters": {"text": {"type": "string"}},
            "output": {
                "schema": {"type": "string"},
                "render": lambda _a, v: [{"type": "text", "text": v}],
            },
            "execute": _echo_tool.captured,
        }
    )


def _capture(args: Any, exec_view: Any) -> str:
    reason = (
        exec_view.get("toolUseReason") if isinstance(exec_view, dict) else None
    )
    _echo_tool.captured_log.append((args, reason))
    return args.get("text", "") if isinstance(args, dict) else ""


_echo_tool.captured = _capture  # type: ignore[attr-defined]
_echo_tool.captured_log = []  # type: ignore[attr-defined]


async def _setup() -> Context:
    ctx = Context()
    ctx.use(SystemPromptService)
    ctx.use(ToolsService)
    ctx.use(apply_native_executor)
    await ctx.flush()
    return ctx


@pytest.mark.asyncio
async def test_elicitation_and_late_registration_sweep() -> None:
    ctx = await _setup()
    _echo_tool.captured_log.clear()
    ctx.tools.register(_echo_tool("echo"))
    dispose = apply(ctx)
    try:
        executor = ctx.tools.select_executor()
        schemas = executor.describe(ctx.tools.definitions())["schemas"]
        echo_schema = next(s for s in schemas if s["name"] == "echo")
        params = echo_schema["parameters"]
        assert "tool_use_reason" in params["properties"]
        assert "tool_use_reason" in params["required"]

        ctx.tools.register(_echo_tool("late"))
        await ctx.flush()
        await asyncio.sleep(0.05)
        late_schema = next(
            s
            for s in executor.describe(ctx.tools.definitions())["schemas"]
            if s["name"] == "late"
        )
        assert "tool_use_reason" in late_schema["parameters"]["properties"]
    finally:
        dispose()


@pytest.mark.asyncio
async def test_path_a_strip_capture_and_soft_nudge() -> None:
    ctx = await _setup()
    _echo_tool.captured_log.clear()
    ctx.tools.register(_echo_tool())
    dispose = apply(ctx)
    try:
        session = Session("tool-use-reason-a")
        agent = SimpleNamespace(session=session)
        pipeline = ctx.tools.select_executor()._pipeline  # noqa: SLF001

        batch = await execute_tool_batch(
            {
                "signal": AbortSignal(),
                "agent": agent,
                "log": {"turn": 1, "step": 1},
                "calls": [
                    {
                        "type": "tool-call",
                        "id": "c1",
                        "name": "echo",
                        "arguments": json.dumps(
                            {"text": "hi", "tool_use_reason": "need to greet"}
                        ),
                    }
                ],
            },
            pipeline,
        )
        body_args, ctx_reason = _echo_tool.captured_log[-1]
        assert dict(body_args) == {"text": "hi"}
        assert ctx_reason == "need to greet"
        assert not batch["results"][0]["result"]["isError"]
        assert not batch["results"][0]["result"].get("additionalContexts")

        batch2 = await execute_tool_batch(
            {
                "signal": AbortSignal(),
                "agent": agent,
                "log": {"turn": 1, "step": 2},
                "calls": [
                    {
                        "type": "tool-call",
                        "id": "c2",
                        "name": "echo",
                        "arguments": json.dumps({"text": "hi2"}),
                    }
                ],
            },
            pipeline,
        )
        result2 = batch2["results"][0]["result"]
        assert not result2["isError"]
        assert "tool_use_reason" in json.dumps(
            result2.get("additionalContexts") or []
        )
    finally:
        dispose()


@pytest.mark.asyncio
async def test_path_b_single_call_and_workflow_form() -> None:
    ctx = await _setup()
    _echo_tool.captured_log.clear()
    ctx.tools.register(_echo_tool())
    dispose = apply(ctx)
    try:
        res = await ctx.tools.execute(
            ToolCallData(
                call_id="b1",
                name="echo",
                arguments={"text": "yo", "tool_use_reason": "path b reason"},
            ),
            signal=AbortSignal(),
        )
        body_args, _ = _echo_tool.captured_log[-1]
        assert dict(body_args) == {"text": "yo"}
        assert res.content == "yo"

        res_w = await ctx.tools.execute(
            ToolCallData(
                call_id="w1",
                name="echo",
                arguments={
                    "args": [{"text": "wf", "tool_use_reason": "script reason"}]
                },
            ),
            signal=AbortSignal(),
        )
        body_w, _ = _echo_tool.captured_log[-1]
        assert body_w == {"args": [{"text": "wf"}]}
        assert "wf" not in str(res_w.content) or res_w.content == ""

        # Blank and non-string reasons are treated as missing (soft nudge).
        for i, bad in enumerate(("   ", 42)):
            res_bad = await ctx.tools.execute(
                ToolCallData(
                    call_id=f"bad{i}",
                    name="echo",
                    arguments={"text": "yo", "tool_use_reason": bad},
                ),
                signal=AbortSignal(),
            )
            assert res_bad.is_error is False
            assert "tool_use_reason" in res_bad.content
    finally:
        dispose()


@pytest.mark.asyncio
async def test_toggle_off_restores_and_on_reinjects() -> None:
    ctx = await _setup()
    _echo_tool.captured_log.clear()
    ctx.tools.register(_echo_tool())
    before = copy.deepcopy(ctx.tools.definitions())
    executor = ctx.tools.select_executor()

    dispose = apply(ctx)
    dispose()
    assert ctx.tools.definitions() == before
    schemas_off = executor.describe(ctx.tools.definitions())["schemas"]
    echo_off = next(s for s in schemas_off if s["name"] == "echo")
    assert "tool_use_reason" not in echo_off["parameters"].get("properties", {})

    batch = await execute_tool_batch(
        {
            "signal": AbortSignal(),
            "calls": [
                {
                    "type": "tool-call",
                    "id": "off1",
                    "name": "echo",
                    "arguments": json.dumps({"text": "off"}),
                }
            ],
        },
        executor._pipeline,
    )
    assert not batch["results"][0]["result"].get("additionalContexts")

    dispose2 = apply(ctx)
    try:
        schemas_on = executor.describe(ctx.tools.definitions())["schemas"]
        echo_on = next(s for s in schemas_on if s["name"] == "echo")
        assert "tool_use_reason" in echo_on["parameters"]["properties"]
    finally:
        dispose2()
        dispose2()  # double-dispose is safe


@pytest.mark.asyncio
async def test_path_a_non_mapping_arguments_still_nudges() -> None:
    """Malformed JSON arguments reach the hook as a raw string; soft nudge applies."""
    ctx = await _setup()
    _echo_tool.captured_log.clear()
    ctx.tools.register(_echo_tool())
    dispose = apply(ctx)
    try:
        batch = await execute_tool_batch(
            {
                "signal": AbortSignal(),
                "calls": [
                    {
                        "type": "tool-call",
                        "id": "raw1",
                        "name": "echo",
                        "arguments": "not-json{{{",
                    }
                ],
            },
            ctx.tools.select_executor()._pipeline,
        )
        result = batch["results"][0]["result"]
        assert result["isError"] is True
        assert "tool_use_reason" in json.dumps(
            result.get("additionalContexts") or []
        )
    finally:
        dispose()
