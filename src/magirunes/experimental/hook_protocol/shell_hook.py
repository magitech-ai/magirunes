"""Standalone shell command hook parsing and subprocess execution."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .types import (
    VALID_DECISIONS,
    HookPoint,
    default_fail_decision,
    pass_decision_for,
)

_STDERR_SUMMARY_LIMIT = 240
_IS_WINDOWS = os.name == "nt"


def _split_command(cmd: str) -> list[str]:
    """Split a hook command line for the host platform.

    POSIX splitting treats backslashes as escapes, which mangles
    Windows paths. Windows splitting keeps quotes, so strip one
    surrounding pair per token.
    """
    if not _IS_WINDOWS:
        return shlex.split(cmd)
    parts = []
    for raw_token in shlex.split(cmd, posix=False):
        token = raw_token
        if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
            token = token[1:-1]
        parts.append(token)
    return parts


def _launch_argv(command: str, args: list[str]) -> list[str]:
    """Resolve *command* to an argv the host can exec directly."""
    resolved = shutil.which(command) or command
    if _IS_WINDOWS and resolved.lower().endswith((".bat", ".cmd")):
        # Batch files cannot be exec'd directly; route via cmd.exe.
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", resolved, *args]
    return [resolved, *args]


@dataclass(frozen=True)
class ShellHook:
    """A declarative shell command hook."""

    handler_id: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    timeout_seconds: float = 30.0
    matcher: str | None = None
    dialect: str = "magitech"
    fail_action: str = "deny"


def _summarize_stderr(text: str) -> str | None:
    stripped = text.strip()
    if not stripped:
        return None
    if len(stripped) <= _STDERR_SUMMARY_LIMIT:
        return stripped
    return stripped[: _STDERR_SUMMARY_LIMIT - 3] + "..."


def parse_shell_hook(
    raw: Mapping[str, Any],
    *,
    handler_id: str,
    matcher: str | None,
    fail_action: str,
) -> ShellHook:
    """Parse one Magitech-native shell hook definition."""
    cmd = str(raw["shell"]).strip()
    if not cmd:
        raise ValueError("hook shell command must be non-empty")
    parts = _split_command(cmd)
    return ShellHook(
        handler_id=handler_id,
        command=parts[0],
        args=[*parts[1:], *[str(a) for a in raw.get("args", ())]],
        env={str(k): str(v) for k, v in raw.get("env", {}).items()},
        timeout_seconds=float(raw.get("timeout", 30.0)),
        matcher=matcher,
        fail_action=fail_action,
    )


def parse_claude_shell_hook(
    raw: Any,
    point: HookPoint,
    suffix: str,
    *,
    matcher: str | None = None,
) -> ShellHook | None:
    """Parse one Claude-dialect command hook entry, or None if unsupported."""
    if not isinstance(raw, Mapping):
        return None
    if str(raw.get("type", "")).lower() != "command":
        return None
    cmd = str(raw.get("command", "")).strip()
    if not cmd:
        return None
    parts = _split_command(cmd)
    effective_matcher = (
        str(raw["matcher"]) if raw.get("matcher") is not None else matcher
    )
    handler_id = str(raw.get("id") or f"claude:{point}:{suffix}")
    return ShellHook(
        handler_id=handler_id,
        command=parts[0],
        args=parts[1:],
        timeout_seconds=float(raw.get("timeout", 30.0)),
        matcher=effective_matcher,
        dialect="claude",
        fail_action=str(
            raw.get("fail_action", "block" if point == "post_tool_use" else "deny")
        ),
    )


async def execute_shell_hook(
    hook: ShellHook,
    point: HookPoint,
    state: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute *hook* as a bounded subprocess with JSON ``HOOK_STATE``."""
    env = os.environ.copy()
    env.update(hook.env)
    env["HOOK_STATE"] = json.dumps(state, default=str)
    pass_decision = pass_decision_for(point)
    fail_decision = default_fail_decision(point, hook.fail_action)

    try:
        proc = await asyncio.create_subprocess_exec(
            *_launch_argv(hook.command, hook.args),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=hook.timeout_seconds
        )
    except TimeoutError:
        return {
            "decision": fail_decision,
            "stderr_summary": f"timed out after {hook.timeout_seconds}s",
            "reason": (
                f"hook '{hook.handler_id}' timed out after {hook.timeout_seconds}s"
            ),
        }
    except OSError as exc:
        return {
            "decision": fail_decision,
            "stderr_summary": _summarize_stderr(str(exc)),
            "reason": f"hook '{hook.handler_id}' failed to launch: {exc}",
        }

    stdout_text = stdout.decode("utf-8", errors="replace").strip()
    stderr_text = stderr.decode("utf-8", errors="replace")
    stderr_summary = _summarize_stderr(stderr_text)
    exit_code = proc.returncode

    parsed_out: Mapping[str, Any] | None = None
    if stdout_text.startswith("{"):
        try:
            parsed_out = json.loads(stdout_text)
        except json.JSONDecodeError:
            parsed_out = None

    contexts: list[dict[str, Any]] = []
    if parsed_out and isinstance(parsed_out.get("additionalContexts"), list):
        contexts = [dict(item) for item in parsed_out["additionalContexts"]]

    if exit_code != 0:
        reason = (
            (parsed_out or {}).get("reason")
            or stderr_summary
            or f"hook '{hook.handler_id}' exited with status {exit_code}"
        )
        return {
            "decision": fail_decision,
            "exit_code": exit_code,
            "stderr_summary": stderr_summary,
            "reason": str(reason),
            "additional_contexts": contexts,
        }

    if parsed_out and str(parsed_out.get("decision", "")) in VALID_DECISIONS:
        decision = str(parsed_out["decision"])
        return {
            "decision": decision,
            "exit_code": exit_code,
            "stderr_summary": stderr_summary,
            "reason": parsed_out.get("reason"),
            "additional_contexts": contexts,
        }

    return {
        "decision": pass_decision,
        "exit_code": exit_code,
        "stderr_summary": stderr_summary,
        "additional_contexts": contexts,
    }


__all__ = [
    "ShellHook",
    "execute_shell_hook",
    "parse_claude_shell_hook",
    "parse_shell_hook",
]
