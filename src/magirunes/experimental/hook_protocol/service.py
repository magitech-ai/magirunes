"""Magitech-native hook protocol for shell commands.

Provides zero-Python ``hooks.json`` configuration for shell commands on
``PreToolUse``/``PostToolUse``/``Stop`` hooks. Optional Claude ``hooks.json``
import supported. All hook invocations and results are logged as
``hook/invoked`` and ``hook/result`` session events.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from animas import Context, Service

# Plugin record types must follow plugin: grammar
HOOK_INVOKED_RECORD = "plugin:hook_protocol/hook_invoked"
HOOK_RESULT_RECORD = "plugin:hook_protocol/hook_result"


@dataclass(frozen=True)
class ShellHook:
    """A shell command hook."""

    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    timeout_seconds: float = 30.0


HookDef = ShellHook


@dataclass
class HookSet:
    """Collected hooks for a single hook point."""

    pre_tool_use: list[HookDef] = field(default_factory=list)
    post_tool_use: list[HookDef] = field(default_factory=list)
    stop: list[HookDef] = field(default_factory=list)


class HookProtocolService(Service):
    """``ctx.hookProtocol``: Declarative shell hook runner."""

    provide = "hookProtocol"

    def __init__(
        self,
        ctx: Context,
        config: Mapping[str, Any] | None = None,
        *,
        hooks_file: str | Path | None = None,
    ) -> None:
        super().__init__(ctx, "hookProtocol")
        cfg = dict(config or {})
        self._hooks_file = Path(hooks_file) if hooks_file else None
        self._hooks = self._load_hooks(cfg, self._hooks_file)

    def _load_hooks(
        self, config: Mapping[str, Any], hooks_file: Path | None
    ) -> HookSet:
        """Load hooks from config, hooks.json file, and optional Claude hooks.json."""
        hooks = HookSet()

        # 1. From component config
        self._load_from_config(config, hooks)

        # 2. From hooks.json file (native format)
        if hooks_file is not None and hooks_file.is_file():
            self._load_from_file(hooks_file, hooks)
            # Also try to load as Claude format if it has the claude structure
            self._load_claude_hooks(hooks_file, hooks)

        # 3. Optional Claude hooks.json import from default location
        claude_hooks = Path.home() / ".claude" / "hooks.json"
        if claude_hooks.is_file() and (
            hooks_file is None or claude_hooks != hooks_file
        ):
            self._load_claude_hooks(claude_hooks, hooks)

        return hooks

    def _load_from_config(self, config: Mapping[str, Any], hooks: HookSet) -> None:
        for point in ("pre_tool_use", "post_tool_use", "stop"):
            for raw in config.get(point, ()):
                hooks.__dict__[point].append(self._parse_hook(raw))

    def _load_from_file(self, path: Path, hooks: HookSet) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for point in ("pre_tool_use", "post_tool_use", "stop"):
            for raw in data.get(point, ()):
                hooks.__dict__[point].append(self._parse_hook(raw))

    def _load_claude_hooks(self, path: Path, hooks: HookSet) -> None:
        """Import compatible hooks from Claude's hooks.json format."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        # Claude format: { "hooks": { "PreToolUse": [...],
        # "PostToolUse": [...], "Stop": [...] } }
        claude_hooks = data.get("hooks", {})
        mapping = {
            "PreToolUse": "pre_tool_use",
            "PostToolUse": "post_tool_use",
            "Stop": "stop",
        }
        for claude_point, our_point in mapping.items():
            for raw in claude_hooks.get(claude_point, ()):
                parsed = self._parse_claude_hook(raw)
                if parsed is not None:
                    hooks.__dict__[our_point].append(parsed)

    def _parse_claude_hook(self, raw: Mapping[str, Any]) -> HookDef | None:
        """Parse a single Claude hook entry (command type only)."""
        hook_type = str(raw.get("type", "")).lower()
        if hook_type == "command":
            cmd = str(raw.get("command", "")).strip()
            if not cmd:
                return None
            parts = shlex.split(cmd)
            return ShellHook(
                command=parts[0],
                args=parts[1:],
                timeout_seconds=float(raw.get("timeout", 30)),
            )
        return None

    def _parse_hook(self, raw: Mapping[str, Any]) -> HookDef:
        """Parse a hook definition from our native format (shell only)."""
        if "shell" not in raw:
            raise ValueError("hook must have 'shell'")
        cmd = str(raw["shell"]).strip()
        if not cmd:
            raise ValueError("hook shell command must be non-empty")
        parts = shlex.split(cmd)
        return ShellHook(
            command=parts[0],
            args=parts[1:] + list(raw.get("args", ())),
            env={str(k): str(v) for k, v in raw.get("env", {}).items()},
            timeout_seconds=float(raw.get("timeout", 30)),
        )

    async def run_hooks(
        self,
        point: str,
        state: Mapping[str, Any],
        *,
        session: Any | None = None,
    ) -> list[dict[str, Any]]:
        """Run all hooks for a given hook point.

        Returns list of results for each hook executed.
        """
        hook_list = getattr(self._hooks, point, [])
        results: list[dict[str, Any]] = []

        for hook in hook_list:
            result = await self._execute_hook(hook, point, state, session=session)
            results.append(result)

        return results

    async def _execute_hook(
        self,
        hook: HookDef,
        point: str,
        state: Mapping[str, Any],
        *,
        session: Any | None = None,
    ) -> dict[str, Any]:
        """Execute a single hook and return its result."""
        hook_id = f"{point}:{id(hook)}"

        # Emit hook/invoked event
        if session is not None:
            session.append_plugin_record(
                HOOK_INVOKED_RECORD,
                {
                    "hook_id": hook_id,
                    "point": point,
                    "state": dict(state),
                },
            )

        try:
            result = await self._execute_shell(hook, state)

            # Emit hook/result event
            if session is not None:
                session.append_plugin_record(
                    HOOK_RESULT_RECORD,
                    {
                        "hook_id": hook_id,
                        "point": point,
                        "success": result.get("success", False),
                        "result": result,
                    },
                )

            return {"hook_id": hook_id, "success": True, "result": result}

        except Exception as exc:  # pragma: no cover - defensive
            error_result = {
                "hook_id": hook_id,
                "success": False,
                "error": str(exc),
            }
            if session is not None:
                session.append_plugin_record(
                    HOOK_RESULT_RECORD,
                    {
                        "hook_id": hook_id,
                        "point": point,
                        "success": False,
                        "error": str(exc),
                    },
                )
            return error_result

    async def _execute_shell(
        self, hook: ShellHook, state: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Execute a shell command hook."""
        # Prepare environment
        env = os.environ.copy()
        env.update(hook.env)
        # Inject state as JSON env var for shell access
        env["HOOK_STATE"] = json.dumps(state, default=str)

        cmd = [hook.command, *hook.args]

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=hook.timeout_seconds
            )
            return {
                "type": "shell",
                "success": proc.returncode == 0,
                "exit_code": proc.returncode,
                "stdout": stdout.decode("utf-8", errors="replace"),
                "stderr": stderr.decode("utf-8", errors="replace"),
            }
        except TimeoutError:
            raise RuntimeError(
                f"Shell hook timed out after {hook.timeout_seconds}s"
            ) from None
        except OSError as exc:
            raise RuntimeError(f"Failed to execute shell hook: {exc}") from exc


async def apply(
    ctx: Context,
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount ``ctx.hookProtocol`` and load hooks from config/hooks.json."""
    cfg = {**(config or {}), **kwargs}
    hooks_file = cfg.get("hooks_file")
    if isinstance(hooks_file, str):
        hooks_file = Path(hooks_file)

    ctx.use(HookProtocolService, dict(cfg), hooks_file=hooks_file)
    await ctx.flush()


apply.inject = []  # type: ignore[attr-defined]

__all__ = [
    "HookProtocolService",
    "HookSet",
    "ShellHook",
    "apply",
]
