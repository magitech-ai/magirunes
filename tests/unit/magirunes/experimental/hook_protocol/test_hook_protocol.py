"""Unit and live-wiring tests for declarative ``experimental/hook-protocol``."""

from __future__ import annotations

import ast
import asyncio
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from animas import Context, EventMode
from magimoire import create_harness
from magimoire.session.store import Session

from magirunes.experimental.hook_protocol import (
    HookProtocolService,
    JevHook,
    ShellHook,
    apply,
)
from magirunes.experimental.hook_protocol import shell_hook as shell_module
from magirunes.experimental.hook_protocol.types import clamp_point_decision
from magirunes.jev_service.service import JevService


def _py_cmd(code: str) -> str:
    return f"{sys.executable} -c {json.dumps(code)}"


def _mount_real_jev(
    ctx: Context,
    responder: Callable[[dict[str, Any]], dict[str, Any]],
) -> JevService:
    """Mount real ``JevService`` backed by an in-memory stub HTTP client."""

    class _StubResponse:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return self._payload

    class _StubClient:
        async def post(self, _url: str, *, json: dict[str, Any]) -> _StubResponse:
            return _StubResponse(responder(json))

        async def aclose(self) -> None:
            return None

    svc = JevService(ctx, {"api_key": "test-key"}, client_factory=_StubClient)
    return svc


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

    # Malformed files are ignored safely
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

    weird_claude = tmp_path / "weird.json"
    weird_claude.write_text(json.dumps({"hooks": []}), encoding="utf-8")
    svc2 = HookProtocolService(
        bad_ctx, {"load_user_claude_hooks": False}, hooks_file=str(weird_claude)
    )
    assert svc2.hooks.pre_tool_use == []
    await bad_ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_hook_protocol_live_waterfall_and_session_flush_drain(
    tmp_path: Path,
) -> None:
    ctx = create_harness(storage_dir=str(tmp_path / "harness"))
    _mount_real_jev(
        ctx,
        lambda req: (
            {"answers": {"passed": {"noul": 0.92}}}
            if "passed" in req["questions"]
            else {
                "answers": {
                    "action": {
                        "choice": "deny",
                        "confidence": 0.9,
                        "probabilities": {"allow": 0.1, "deny": 0.9},
                    }
                }
            }
        ),
    )
    await ctx.flush()
    agent = await ctx.agentLoop.create("sess-hook-1")
    session: Session = agent.session
    session.append("turn/start", {"turn": 1})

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
                    "id": "clamp-block",
                    "matcher": "^blocked_pre$",
                    "jev": {"question": "Safe?", "threshold": 0.99},
                    "fail_action": "block",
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

    # fail_action="block" on pre_tool_use clamps to deny (never fail-open)
    clamped = await ctx.waterfall(
        "tools/pre-execute",
        {"name": "blocked_pre", "arguments": {}, "agent": agent},
        default_handler=lambda _e=None: {"kind": "allow"},
    )
    assert clamped["kind"] == "deny"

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
    assert await svc.run_hooks("pre_tool_use", {}, tool_name=None) == []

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

    # PostToolUse blocks with feedback
    blocked = await ctx.waterfall(
        "tools/post-execute",
        {"name": "bad_out", "arguments": {}, "agent": agent},
        {"content": [], "isError": True},
        default_handler=lambda *_a: {"kind": "accept"},
    )
    assert blocked["kind"] == "block"
    assert "exited with status 1" in blocked["feedback"][0]["text"]

    # turn/end runs Stop hooks & flush drains them before durability persistence
    session.append("turn/end", {"turn": 1, "reason": {"kind": "completed"}})
    await ctx.sessions.flush(session)

    invoked = [ev for ev in session.events if ev.type == "hook/invoked"]
    results = [ev for ev in session.events if ev.type == "hook/result"]
    assert len(invoked) >= 6
    assert len(results) >= 6
    assert any(
        ev.payload["handlerId"] == "stop-shell" and ev.payload["decision"] == "stop"
        for ev in results
    )
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_hook_protocol_real_jev_variants_and_shell_edges(tmp_path: Path) -> None:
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
    assert (await ctx.hookProtocol.run_hooks("pre_tool_use", {"turn": 2}))[0][
        "decision"
    ] == "deny"
    assert (await ctx.hookProtocol.run_hooks("post_tool_use", {"turn": 2}))[0][
        "decision"
    ] == "block"
    await ctx.fiber.dispose()

    # 2. Real JevService Choice variants
    def _make_choice_resp(
        choice: str, conf: float
    ) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def _resp(_req: dict[str, Any]) -> dict[str, Any]:
            return {
                "answers": {
                    "action": {
                        "choice": choice,
                        "confidence": conf,
                        "probabilities": {choice: conf},
                    }
                }
            }

        return _resp

    def _raise_resp(_req: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("boom")

    for responder, expected in [
        (_make_choice_resp("allow", 0.2), "deny"),
        (_make_choice_resp("allow", 0.9), "allow"),
        (_make_choice_resp("ask", 0.9), "ask"),
        (_make_choice_resp("weird", 0.9), "deny"),
        (_raise_resp, "deny"),
    ]:
        c = Context()
        _mount_real_jev(c, responder)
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

    # 3. Binary Noul rejection & pass through real JevService
    prob = 0.2
    c_bin = Context()
    _mount_real_jev(c_bin, lambda _req: {"answers": {"passed": {"noul": prob}}})
    svc_bin = HookProtocolService(
        c_bin,
        {
            "load_user_claude_hooks": False,
            "pre_tool_use": [{"id": "jb", "jev": {"question": "Safe?"}}],
            "stop": [{"id": "jstop", "jev": {"question": "Stop?"}}],
        },
    )
    assert (await svc_bin.run_hooks("pre_tool_use", {}))[0]["decision"] == "deny"
    prob = 0.95
    assert (await svc_bin.run_hooks("stop", {}))[0]["decision"] == "stop"
    await c_bin.fiber.dispose()

    # 4. Point decision clamping helpers
    assert clamp_point_decision("post_tool_use", "weird", "block") == "block"
    assert clamp_point_decision("stop", "weird", "stop") == "stop"

    # 5. Shell edge cases + done-callback exception logging + dispose cancel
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
                {"id": "oserr", "shell": str(tmp_path / "does-not-exist-cmd")},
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
                {"id": "jsonscalar", "shell": _py_cmd("print('[1, 2]')")},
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
            "stop": [
                {"id": "stop-slow", "shell": _py_cmd("import time; time.sleep(0.2)")}
            ],
        },
    )
    await c_sh.flush()
    svc_sh: HookProtocolService = c_sh.hookProtocol
    sess = Session.create("sess-sh")
    out_pre = await svc_sh.run_hooks("pre_tool_use", {"turn": 1}, session=sess)
    assert [r["decision"] for r in out_pre] == [
        "deny",
        "deny",
        "allow",
        "deny",
        "allow",
    ]
    blocked = await c_sh.waterfall(
        "tools/post-execute",
        {"name": "any", "arguments": {}, "agent": SimpleNamespace(session=sess)},
        {"content": [], "isError": False},
        default_handler=lambda *_a: {"kind": "accept"},
    )
    assert blocked["kind"] == "block"
    assert blocked["additionalContexts"] == [{"type": "text", "text": "x"}]

    # Flush when no stop tasks are pending hits false branch
    await svc_sh._on_session_flush(sess)
    # Direct done-callback on a failing task logs warning without leaking exception
    failing_task: asyncio.Task[None] = asyncio.get_running_loop().create_task(
        asyncio.sleep(0)
    )
    await failing_task
    err_fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    err_fut.set_exception(RuntimeError("stop hook crashed"))
    svc_sh._on_stop_done(err_fut)  # type: ignore[arg-type]

    # Stop hook in flight when context disposes is cleanly canceled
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


def test_shell_and_jev_hooks_enforce_separation_of_concerns() -> None:
    """Shell hook and Jev gate modules have zero cross-imports or leaked concerns."""
    pkg_dir = (
        Path(__file__).resolve().parents[5]
        / "src"
        / "magirunes"
        / "experimental"
        / "hook_protocol"
    )

    def _imported_modules(path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        mods: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    mods.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module)
        return mods

    shell_imports = _imported_modules(pkg_dir / "shell_hook.py")
    jev_imports = _imported_modules(pkg_dir / "jev_hook.py")

    assert not (shell_imports & {"jev_hook", "animas"})
    assert not any("jev" in mod for mod in shell_imports)
    assert not (jev_imports & {"shell_hook", "asyncio", "os", "shlex", "subprocess"})


def test_shell_command_split_and_launch_per_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shell_module, "_IS_WINDOWS", False)
    assert shell_module._split_command("python -c 'print(1)'") == [
        "python",
        "-c",
        "print(1)",
    ]
    monkeypatch.setattr(shell_module.shutil, "which", lambda _cmd: "/usr/bin/python")
    assert shell_module._launch_argv("python", ["-V"]) == ["/usr/bin/python", "-V"]

    # Windows paths keep their backslashes; quoted tokens lose one
    # surrounding pair.
    monkeypatch.setattr(shell_module, "_IS_WINDOWS", True)
    assert shell_module._split_command(
        r'C:\Python\python.exe -c "import sys; sys.exit(2)"'
    ) == [r"C:\Python\python.exe", "-c", "import sys; sys.exit(2)"]
    assert shell_module._split_command(r'"C:\Program Files\py.exe" -V') == [
        r"C:\Program Files\py.exe",
        "-V",
    ]
    assert shell_module._split_command("run 'x'") == ["run", "x"]

    # Batch files route through cmd.exe; unresolved names pass through.
    monkeypatch.setattr(shell_module.shutil, "which", lambda _cmd: r"C:\tools\hook.BAT")
    monkeypatch.delenv("COMSPEC", raising=False)
    assert shell_module._launch_argv("hook", ["a"]) == [
        "cmd.exe",
        "/c",
        r"C:\tools\hook.BAT",
        "a",
    ]
    monkeypatch.setattr(shell_module.shutil, "which", lambda _cmd: None)
    assert shell_module._launch_argv("missing-cmd", []) == ["missing-cmd"]
