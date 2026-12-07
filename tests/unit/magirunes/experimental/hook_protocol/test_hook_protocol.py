"""Unit and live-wiring tests for declarative ``experimental/hook-protocol``."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from animas import Context, EventMode
from magimoire.session.store import Session

from magirunes.experimental.hook_protocol import (
    HookProtocolService,
    JevHook,
    ShellHook,
    apply,
)


def _py_cmd(code: str) -> str:
    return f"{sys.executable} -c {json.dumps(code)}"


class _FakeJev:
    def __init__(
        self,
        *,
        sys_answer: bool = True,
        sys_conf: float = 0.9,
        choice_val: str = "allow",
        choice_conf: float = 0.9,
        exc: Exception | None = None,
    ) -> None:
        self.sys_answer = sys_answer
        self.sys_conf = sys_conf
        self.choice_val = choice_val
        self.choice_conf = choice_conf
        self.exc = exc
        self.calls: list[tuple[str, str]] = []

    async def system_one(
        self, state: Any, question: str, *, session: Any = None, source: str = ""
    ) -> Any:
        self.calls.append(("system_one", source))
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(answer=self.sys_answer, confidence=self.sys_conf)

    async def choice(
        self,
        state: Any,
        question: str,
        criteria: dict[str, str],
        *,
        session: Any = None,
        source: str = "",
    ) -> Any:
        self.calls.append(("choice", source))
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(choice=self.choice_val, confidence=self.choice_conf)


def _mount_jev(ctx: Context, fake: Any) -> None:
    ctx._services["jev"] = fake  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_hook_protocol_parses_native_jev_and_claude_hooks(tmp_path: Path) -> None:
    hooks_file = tmp_path / "hooks.json"
    hooks_file.write_text(
        json.dumps(
            {
                "pre_tool_use": [
                    {
                        "id": "pre-shell",
                        "matcher": "bash|exec",
                        "shell": sys.executable,
                        "args": ["-c", "print('ok')"],
                        "env": {"CUSTOM": "1"},
                    },
                    {
                        "id": "pre-jev-bin",
                        "matcher": "*",
                        "jev": {
                            "question": "Is this tool call safe?",
                            "threshold": 0.7,
                        },
                    },
                    {
                        "id": "pre-jev-choice",
                        "jev": {
                            "question": "Pick action",
                            "criteria": {"allow": "safe", "deny": "unsafe"},
                            "threshold": 0.6,
                        },
                    },
                ],
                "post_tool_use": [],
                "stop": [],
            }
        ),
        encoding="utf-8",
    )
    claude_file = tmp_path / "claude_hooks.json"
    claude_file.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "write_file",
                            "hooks": [
                                {"type": "command", "command": f"{sys.executable} -V"},
                                {"type": "prompt", "command": "ignored"},
                                {"type": "command", "command": "   "},
                                "not-a-mapping",
                            ],
                        },
                        {"type": "command", "command": f"{sys.executable} -V"},
                        {"type": "other"},
                    ],
                    "PostToolUse": [
                        {"type": "command", "command": f"{sys.executable} -V"},
                    ],
                }
            }
        ),
        encoding="utf-8",
    )
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{broken", encoding="utf-8")

    ctx = Context()
    apply(
        ctx,
        config={
            "hooks_file": str(hooks_file),
            "claude_hooks_file": str(claude_file),
            "load_user_claude_hooks": False,
        },
    )
    await ctx.flush()
    svc: HookProtocolService = ctx.hookProtocol
    assert len(svc.hooks.pre_tool_use) == 5
    assert isinstance(svc.hooks.pre_tool_use[0], ShellHook)
    assert isinstance(svc.hooks.pre_tool_use[1], JevHook)
    assert svc.hooks.pre_tool_use[2].criteria == {"allow": "safe", "deny": "unsafe"}
    assert svc.hooks.pre_tool_use[3].dialect == "claude"
    assert svc.hooks.pre_tool_use[3].matcher == "write_file"
    assert len(svc.hooks.post_tool_use) == 1

    # Direct helpers on malformed files
    assert HookProtocolService._read_json(bad_file) is None
    list_file = tmp_path / "list.json"
    list_file.write_text("[]", encoding="utf-8")
    assert HookProtocolService._read_json(list_file) is None
    mal_ctx = Context()
    HookProtocolService(
        mal_ctx,
        {"load_user_claude_hooks": False},
        hooks_file=bad_file,
        claude_hooks_file=list_file,
    )
    await mal_ctx.fiber.dispose()

    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_hook_protocol_validation_and_default_home_loading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    (fake_home / ".claude").mkdir(parents=True)
    (fake_home / ".claude" / "hooks.json").write_text(
        json.dumps({"hooks": {"Stop": [{"type": "command", "command": "echo hi"}]}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))

    ctx = Context()
    apply(ctx)
    await ctx.flush()
    assert len(ctx.hookProtocol.hooks.stop) == 1
    assert ctx.hookProtocol.hooks.stop[0].dialect == "claude"
    await ctx.fiber.dispose()

    bad_ctx = Context()
    with pytest.raises(ValueError, match=r"shell.*jev"):
        HookProtocolService(bad_ctx, {"pre_tool_use": [{}]})
    with pytest.raises(ValueError, match="non-empty"):
        HookProtocolService(bad_ctx, {"pre_tool_use": [{"shell": "   "}]})
    with pytest.raises(ValueError, match=r"jev\.question"):
        HookProtocolService(bad_ctx, {"pre_tool_use": [{"jev": "bad"}]})
    with pytest.raises(ValueError, match=r"jev\.question"):
        HookProtocolService(bad_ctx, {"pre_tool_use": [{"jev": {"question": "  "}}]})

    # Non-mapping 'hooks' in Claude file is ignored cleanly
    weird_claude = tmp_path / "weird.json"
    weird_claude.write_text(json.dumps({"hooks": []}), encoding="utf-8")
    svc2 = HookProtocolService(
        bad_ctx, {"load_user_claude_hooks": False}, hooks_file=str(weird_claude)
    )
    assert svc2.hooks.pre_tool_use == []
    await bad_ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_hook_protocol_live_waterfall_and_session_events(tmp_path: Path) -> None:
    session = Session.create("sess-hook-1")
    session.append("turn/start", {"turn": 1})
    agent = SimpleNamespace(session=session)

    ctx = Context()
    _mount_jev(ctx, _FakeJev(sys_answer=True, sys_conf=0.95))
    apply(
        ctx,
        config={
            "load_user_claude_hooks": False,
            "pre_tool_use": [
                {
                    "id": "deny-danger",
                    "matcher": "^danger$",
                    "shell": _py_cmd(
                        "import sys; sys.stderr.write('nope'); sys.exit(2)"
                    ),
                },
                {
                    "id": "ask-jev",
                    "matcher": "^ask_me$",
                    "jev": {"question": "Safe?", "threshold": 0.99},
                    "fail_action": "ask",
                },
                {
                    "id": "allow-jev",
                    "matcher": "^safe$",
                    "jev": {"question": "Safe?", "threshold": 0.8},
                },
            ],
            "post_tool_use": [
                {
                    "id": "ctx-add",
                    "matcher": "^safe$",
                    "shell": _py_cmd(
                        "import json; "
                        'print(json.dumps({"additionalContexts": '
                        '[{"type": "text", "text": "note"}]}))'
                    ),
                },
                {
                    "id": "block-bad",
                    "matcher": "^bad_out$",
                    "shell": _py_cmd("import sys; sys.exit(1)"),
                },
            ],
            "stop": [
                {
                    "id": "stop-shell",
                    "shell": _py_cmd(
                        "import json; print(json.dumps({'decision': 'stop'}))"
                    ),
                }
            ],
        },
    )
    await ctx.flush()
    svc: HookProtocolService = ctx.hookProtocol

    # PreToolUse deny short-circuits downstream handler
    seen: list[str] = []

    async def _downstream_pre(ev: dict[str, Any], _next: Any) -> dict[str, Any]:
        seen.append(ev["name"])
        return {"kind": "allow"}

    ctx.on("tools/pre-execute", _downstream_pre, mode=EventMode.WATERFALL)

    denied = await ctx.waterfall(
        "tools/pre-execute",
        {"name": "danger", "arguments": {}, "agent": agent},
        default_handler=lambda _e=None: {"kind": "allow"},
    )
    assert denied == {"kind": "deny", "reason": "nope"}
    assert seen == []

    # PreToolUse Jev low-confidence asks
    asked = await ctx.waterfall(
        "tools/pre-execute",
        {"name": "ask_me", "arguments": {}, "agent": agent},
        default_handler=lambda _e=None: {"kind": "allow"},
    )
    assert asked["kind"] == "ask"

    # PreToolUse Jev high-confidence passes through to downstream handler
    allowed = await ctx.waterfall(
        "tools/pre-execute",
        {"name": "safe", "arguments": {}, "agent": agent},
        default_handler=lambda _e=None: {"kind": "allow"},
    )
    assert allowed == {"kind": "allow"}
    assert seen == ["safe"]

    # Matcher skips when tool_name is None/empty
    empty_tool = await svc.run_hooks("pre_tool_use", {}, tool_name=None)
    assert empty_tool == []

    # PostToolUse appends additionalContexts
    async def _downstream_post(
        _ev: dict[str, Any], _res: dict[str, Any], _next: Any
    ) -> dict[str, Any]:
        return {
            "kind": "accept",
            "additionalContexts": [{"type": "text", "text": "base"}],
        }

    ctx.on("tools/post-execute", _downstream_post, mode=EventMode.WATERFALL)
    accepted = await ctx.waterfall(
        "tools/post-execute",
        {"name": "safe", "arguments": {}, "agent": agent},
        {"content": [], "isError": False},
        default_handler=lambda *_a: {"kind": "accept"},
    )
    assert accepted == {
        "kind": "accept",
        "additionalContexts": [
            {"type": "text", "text": "base"},
            {"type": "text", "text": "note"},
        ],
    }

    # PostToolUse blocks with feedback and merges contexts from prior hooks
    blocked = await ctx.waterfall(
        "tools/post-execute",
        {"name": "bad_out", "arguments": {}, "agent": agent},
        {"content": [], "isError": True},
        default_handler=lambda *_a: {"kind": "accept"},
    )
    assert blocked["kind"] == "block"
    assert "exited with status 1" in blocked["feedback"][0]["text"]

    # Non-turn/end session event is ignored; turn/end runs Stop hooks
    class _Evt:
        def __init__(self, etype: str, payload: dict[str, Any]) -> None:
            self.type = etype
            self.payload = payload

    ctx.emit("session/event", session, _Evt("step/start", {}))
    ctx.emit(
        "session/event",
        session,
        _Evt("turn/end", {"turn": 1, "reason": {"kind": "completed"}}),
    )
    await svc.drain_stop_hooks()

    invoked = [ev for ev in session.events if ev.type == "hook/invoked"]
    results = [ev for ev in session.events if ev.type == "hook/result"]
    assert len(invoked) >= 5
    assert len(results) >= 5
    assert any(
        ev.payload["handlerId"] == "stop-shell" and ev.payload["decision"] == "stop"
        for ev in results
    )
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_hook_protocol_jev_branches_and_shell_edge_cases(tmp_path: Path) -> None:
    # 1. Missing ctx.jev fails closed
    ctx = Context()
    apply(
        ctx,
        config={
            "load_user_claude_hooks": False,
            "pre_tool_use": [
                {"id": "j1", "jev": {"question": "Ok?"}},
            ],
            "post_tool_use": [
                {"id": "j2", "fail_action": "deny", "jev": {"question": "Ok?"}},
            ],
        },
    )
    await ctx.flush()
    res_no_jev = await ctx.hookProtocol.run_hooks("pre_tool_use", {"turn": 2})
    assert res_no_jev[0]["decision"] == "deny"
    res_post_no_jev = await ctx.hookProtocol.run_hooks("post_tool_use", {"turn": 2})
    assert res_post_no_jev[0]["decision"] == "block"
    await ctx.fiber.dispose()

    # 2. Choice variants: low confidence, mapped choice, unknown choice, exception
    for fake, expected in [
        (_FakeJev(choice_val="allow", choice_conf=0.2), "deny"),
        (_FakeJev(choice_val="allow", choice_conf=0.9), "allow"),
        (_FakeJev(choice_val="ask", choice_conf=0.9), "ask"),
        (_FakeJev(choice_val="weird", choice_conf=0.9), "deny"),
        (_FakeJev(exc=RuntimeError("boom")), "deny"),
    ]:
        c = Context()
        _mount_jev(c, fake)
        svc = HookProtocolService(
            c,
            {
                "load_user_claude_hooks": False,
                "pre_tool_use": [
                    {
                        "id": "jc",
                        "jev": {
                            "question": "Q",
                            "criteria": {"allow": "a", "ask": "b"},
                            "threshold": 0.5,
                        },
                    }
                ],
            },
        )
        out = await svc.run_hooks("pre_tool_use", {})
        assert out[0]["decision"] == expected
        await c.fiber.dispose()

    # 3. Binary system_one rejection and stop pass_decision
    c_bin = Context()
    _mount_jev(c_bin, _FakeJev(sys_answer=False, sys_conf=0.95))
    svc_bin = HookProtocolService(
        c_bin,
        {
            "load_user_claude_hooks": False,
            "pre_tool_use": [{"id": "jb", "jev": {"question": "Safe?"}}],
            "stop": [{"id": "jstop", "jev": {"question": "Stop?"}}],
        },
    )
    assert (await svc_bin.run_hooks("pre_tool_use", {}))[0]["decision"] == "deny"
    _mount_jev(c_bin, _FakeJev(sys_answer=True, sys_conf=0.95))
    assert (await svc_bin.run_hooks("stop", {}))[0]["decision"] == "stop"
    await c_bin.fiber.dispose()

    # 4. Shell timeout, OS error, malformed JSON stdout, decision JSON, long stderr
    c_sh = Context()
    apply(
        c_sh,
        config={
            "load_user_claude_hooks": False,
            "pre_tool_use": [
                {
                    "id": "timeout",
                    "shell": _py_cmd("import time; time.sleep(0.5)"),
                    "timeout": 0.02,
                },
                {
                    "id": "oserr",
                    "shell": str(tmp_path / "does-not-exist-cmd"),
                },
                {
                    "id": "badjson",
                    "shell": _py_cmd(
                        "import sys; sys.stderr.write('x' * 300); print('{bad')"
                    ),
                },
                {
                    "id": "jsondeny",
                    "shell": _py_cmd(
                        'import json; print(json.dumps({"decision": "deny"}))'
                    ),
                },
                {
                    "id": "jsonscalar",
                    "shell": _py_cmd("print('[1, 2]')"),
                },
            ],
            "post_tool_use": [
                {
                    "id": "post-ctx",
                    "shell": _py_cmd(
                        "import sys, json; "
                        'print(json.dumps({"additionalContexts": '
                        '[{"type": "text", "text": "x"}]})); sys.exit(1)'
                    ),
                }
            ],
            "stop": [{"id": "stop-noop", "shell": _py_cmd("print('done')")}],
        },
    )
    await c_sh.flush()
    svc_sh = c_sh.hookProtocol
    sess = Session.create("sess-sh")
    out_pre = await svc_sh.run_hooks("pre_tool_use", {"turn": 1}, session=sess)
    assert [r["decision"] for r in out_pre] == [
        "deny",
        "deny",
        "allow",
        "deny",
        "allow",
    ]
    c_sh.emit(
        "session/event",
        sess,
        SimpleNamespace(
            type="turn/end", payload={"turn": 1, "reason": {"kind": "completed"}}
        ),
    )
    # PostToolUse with empty stop_tasks drain & additionalContexts on block
    blocked = await c_sh.waterfall(
        "tools/post-execute",
        {"name": "any", "arguments": {}, "agent": SimpleNamespace(session=sess)},
        {"content": [], "isError": False},
        default_handler=lambda *_a: {"kind": "accept"},
    )
    assert blocked["kind"] == "block"
    assert blocked["additionalContexts"] == [{"type": "text", "text": "x"}]
    await svc_sh.drain_stop_hooks()
    # Second drain when _stop_tasks is empty hits false branch cleanly
    await svc_sh.drain_stop_hooks()
    # Dispose cancels still-running stop hook task cleanly
    c_sh.emit(
        "session/event",
        sess,
        SimpleNamespace(
            type="turn/end", payload={"turn": 2, "reason": {"kind": "completed"}}
        ),
    )
    await c_sh.fiber.dispose()


@pytest.mark.asyncio
async def test_hook_protocol_stop_empty_and_post_passthrough() -> None:
    ctx = Context()
    apply(
        ctx,
        config={
            "load_user_claude_hooks": False,
            "post_tool_use": [
                {"id": "ok", "shell": _py_cmd("print('clean')")},
            ],
        },
    )
    await ctx.flush()
    ctx.emit(
        "session/event",
        Session.create("s-empty-stop"),
        SimpleNamespace(type="turn/end", payload={"turn": 1, "reason": {}}),
    )
    res = await ctx.waterfall(
        "tools/post-execute",
        {"name": "t", "arguments": {}},
        {"content": [], "isError": False},
        default_handler=lambda *_a: {"kind": "accept"},
    )
    assert res == {"kind": "accept"}
    await ctx.fiber.dispose()
