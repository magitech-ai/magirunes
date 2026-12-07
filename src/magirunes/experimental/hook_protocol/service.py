"""Magitech-native declarative hook protocol orchestrator.

Loads ``hooks.json`` and optional Claude ``hooks.json`` rules, delegates shell
command execution to :mod:`.shell_hook` and declarative Jev-gate evaluation to
:mod:`.jev_hook`, logs core ``hook/invoked`` and ``hook/result`` session events,
and wires into live ``tools/pre-execute``, ``tools/post-execute``, and
``session/event`` (``turn/end``) pipelines.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from animas import Context, EventMode, Service
from magimoire.session.events import EventType

from .jev_hook import JevHook, execute_jev_hook, parse_jev_hook
from .shell_hook import (
    ShellHook,
    execute_shell_hook,
    parse_claude_shell_hook,
    parse_shell_hook,
)
from .types import HookPoint, matches_tool

_CLAUDE_POINT_MAP: dict[str, HookPoint] = {
    "PreToolUse": "pre_tool_use",
    "PostToolUse": "post_tool_use",
    "Stop": "stop",
}

HookDef = ShellHook | JevHook


@dataclass
class HookSet:
    """Collected hooks grouped by Magitech hook point."""

    pre_tool_use: list[HookDef] = field(default_factory=list)
    post_tool_use: list[HookDef] = field(default_factory=list)
    stop: list[HookDef] = field(default_factory=list)


def _resolve_turn(state: Mapping[str, Any], session: Any | None) -> int:
    raw_turn = state.get("turn")
    if isinstance(raw_turn, int) and not isinstance(raw_turn, bool) and raw_turn >= 0:
        return raw_turn
    events = getattr(session, "events", None)
    if events:
        turns = sum(1 for ev in events if getattr(ev, "type", None) == "turn/start")
        return max(turns, 1)
    return 1


def _append_session_hook_event(
    session: Any | None,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    append = getattr(session, "append", None)
    if callable(append):
        append(event_type, payload)


class HookProtocolService(Service):
    """``ctx.hookProtocol``: Declarative hook orchestrator."""

    provide = "hookProtocol"

    def __init__(
        self,
        ctx: Context,
        config: Mapping[str, Any] | None = None,
        *,
        hooks_file: str | Path | None = None,
        claude_hooks_file: str | Path | None = None,
    ) -> None:
        super().__init__(ctx, "hookProtocol")
        cfg = dict(config or {})
        raw_file = hooks_file if hooks_file is not None else cfg.get("hooks_file")
        self._hooks_file = Path(raw_file) if raw_file else None
        raw_claude = (
            claude_hooks_file
            if claude_hooks_file is not None
            else cfg.get("claude_hooks_file")
        )
        self._claude_hooks_file = (
            Path(raw_claude)
            if raw_claude is not None
            else (
                Path.home() / ".claude" / "hooks.json"
                if bool(cfg.get("load_user_claude_hooks", True))
                else None
            )
        )
        self._hooks = self._load_hooks(cfg)
        self._unsubs: list[Callable[[], Any]] = []
        self._stop_tasks: set[asyncio.Task[Any]] = set()

    async def init(self) -> Callable[[], None]:
        """Subscribe to live tool and turn-end lifecycle hooks."""
        self._unsubs.append(
            self.ctx.on(
                "tools/pre-execute",
                self._on_pre_execute,
                mode=EventMode.WATERFALL,
            )
        )
        self._unsubs.append(
            self.ctx.on(
                "tools/post-execute",
                self._on_post_execute,
                mode=EventMode.WATERFALL,
            )
        )
        self._unsubs.append(self.ctx.on("session/event", self._on_session_event))
        self._unsubs.append(
            self.ctx.on("session/flush", self._on_session_flush, prepend=True)
        )

        def dispose() -> None:
            while self._unsubs:
                unsub = self._unsubs.pop()
                unsub()
            for task in list(self._stop_tasks):
                task.cancel()
            self._stop_tasks.clear()

        return dispose

    async def _on_session_flush(self, _session: Any = None) -> None:
        """Wait for any pending asynchronous Stop hooks before flushing durability."""
        if self._stop_tasks:
            tasks = list(self._stop_tasks)
            await asyncio.gather(*tasks, return_exceptions=True)

    def _on_stop_done(self, task: asyncio.Task[Any]) -> None:
        self._stop_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                self.ctx.logger.warning(f"hook-protocol stop hook failed: {exc}")

    @property
    def hooks(self) -> HookSet:
        """Loaded hooks grouped by point."""
        return self._hooks

    def _load_hooks(self, config: Mapping[str, Any]) -> HookSet:
        hooks = HookSet()
        self._load_native_mapping(config, hooks)
        if self._hooks_file is not None and self._hooks_file.is_file():
            data = self._read_json(self._hooks_file)
            if data is not None:
                self._load_native_mapping(data, hooks)
                self._load_claude_mapping(data, hooks)
        if (
            self._claude_hooks_file is not None
            and self._claude_hooks_file != self._hooks_file
            and self._claude_hooks_file.is_file()
        ):
            data = self._read_json(self._claude_hooks_file)
            if data is not None:
                self._load_claude_mapping(data, hooks)
        return hooks

    @staticmethod
    def _read_json(path: Path) -> Mapping[str, Any] | None:
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return loaded if isinstance(loaded, Mapping) else None

    def _load_native_mapping(self, data: Mapping[str, Any], hooks: HookSet) -> None:
        for point in ("pre_tool_use", "post_tool_use", "stop"):
            items = data.get(point, ())
            for idx, raw in enumerate(items):
                hooks.__dict__[point].append(self._parse_native_hook(raw, point, idx))

    def _load_claude_mapping(self, data: Mapping[str, Any], hooks: HookSet) -> None:
        claude_hooks = data.get("hooks")
        if not isinstance(claude_hooks, Mapping):
            return
        for claude_point, our_point in _CLAUDE_POINT_MAP.items():
            for group_idx, raw in enumerate(claude_hooks.get(claude_point, ())):
                if isinstance(raw, Mapping) and "hooks" in raw:
                    matcher = (
                        str(raw["matcher"]) if raw.get("matcher") is not None else None
                    )
                    for sub_idx, inner in enumerate(raw.get("hooks", ())):
                        parsed = parse_claude_shell_hook(
                            inner,
                            our_point,
                            f"{group_idx}.{sub_idx}",
                            matcher=matcher,
                        )
                        if parsed is not None:
                            hooks.__dict__[our_point].append(parsed)
                else:
                    parsed = parse_claude_shell_hook(raw, our_point, str(group_idx))
                    if parsed is not None:
                        hooks.__dict__[our_point].append(parsed)

    def _parse_native_hook(
        self, raw: Mapping[str, Any], point: str, index: int
    ) -> HookDef:
        handler_id = str(raw.get("id") or f"{point}:{index}")
        matcher = str(raw["matcher"]) if raw.get("matcher") is not None else None
        fail_action = str(
            raw.get("fail_action", "block" if point == "post_tool_use" else "deny")
        )
        if "jev" in raw:
            return parse_jev_hook(
                raw,
                handler_id=handler_id,
                matcher=matcher,
                fail_action=fail_action,
            )
        if "shell" not in raw:
            raise ValueError("hook must define 'shell' or 'jev'")
        return parse_shell_hook(
            raw,
            handler_id=handler_id,
            matcher=matcher,
            fail_action=fail_action,
        )

    async def run_hooks(
        self,
        point: HookPoint,
        state: Mapping[str, Any],
        *,
        session: Any | None = None,
        tool_name: str | None = None,
        turn: int | None = None,
    ) -> list[dict[str, Any]]:
        """Run all matching hooks for *point* and return per-hook results."""
        hook_list: list[HookDef] = getattr(self._hooks, point)
        resolved_turn = _resolve_turn(state, session) if turn is None else turn
        results: list[dict[str, Any]] = []
        for hook in hook_list:
            if not matches_tool(hook.matcher, tool_name):
                continue
            results.append(
                await self._execute_hook(
                    hook,
                    point,
                    state,
                    session=session,
                    turn=resolved_turn,
                )
            )
        return results

    async def _execute_hook(
        self,
        hook: HookDef,
        point: HookPoint,
        state: Mapping[str, Any],
        *,
        session: Any | None,
        turn: int,
    ) -> dict[str, Any]:
        invoked_payload: dict[str, Any] = {
            "turn": turn,
            "point": point,
            "dialect": hook.dialect,
            "handlerId": hook.handler_id,
        }
        if hook.matcher is not None:
            invoked_payload["matcher"] = hook.matcher
        _append_session_hook_event(session, EventType.HOOK_INVOKED, invoked_payload)

        started = time.monotonic()
        if isinstance(hook, JevHook):
            outcome = await execute_jev_hook(
                self.ctx, hook, point, state, session=session
            )
        else:
            outcome = await execute_shell_hook(hook, point, state)
        duration_ms = round((time.monotonic() - started) * 1000.0, 3)

        result_payload: dict[str, Any] = {
            "turn": turn,
            "point": point,
            "handlerId": hook.handler_id,
            "decision": outcome["decision"],
            "durationMs": duration_ms,
        }
        if outcome.get("exit_code") is not None:
            result_payload["exitCode"] = outcome["exit_code"]
        if outcome.get("stderr_summary"):
            result_payload["stderrSummary"] = outcome["stderr_summary"]
        _append_session_hook_event(session, EventType.HOOK_RESULT, result_payload)

        return {
            "handler_id": hook.handler_id,
            "decision": outcome["decision"],
            "reason": outcome.get("reason"),
            "additional_contexts": outcome.get("additional_contexts", []),
            "exit_code": outcome.get("exit_code"),
            "duration_ms": duration_ms,
        }

    async def _on_pre_execute(
        self, exec_view: dict[str, Any], next_fn: Callable[..., Awaitable[Any]]
    ) -> Any:
        agent = exec_view.get("agent")
        session = getattr(agent, "session", None)
        tool_name = str(exec_view.get("name", ""))
        state = {
            "point": "PreToolUse",
            "tool": tool_name,
            "arguments": exec_view.get("arguments", {}),
            "session_id": getattr(session, "session_id", None),
        }
        results = await self.run_hooks(
            "pre_tool_use",
            state,
            session=session,
            tool_name=tool_name,
        )
        for res in results:
            decision = res["decision"]
            if decision == "ask":
                return {
                    "kind": "ask",
                    "reason": res.get("reason")
                    or f"hook '{res['handler_id']}' returned 'ask'",
                }
            if decision != "allow":
                return {
                    "kind": "deny",
                    "reason": res.get("reason")
                    or f"hook '{res['handler_id']}' returned '{decision}'",
                }
        return await next_fn(exec_view)

    async def _on_post_execute(
        self,
        exec_view: dict[str, Any],
        result: Mapping[str, Any],
        next_fn: Callable[..., Awaitable[Any]],
    ) -> Any:
        agent = exec_view.get("agent")
        session = getattr(agent, "session", None)
        tool_name = str(exec_view.get("name", ""))
        state = {
            "point": "PostToolUse",
            "tool": tool_name,
            "arguments": exec_view.get("arguments", {}),
            "is_error": bool(result.get("isError", False)),
            "session_id": getattr(session, "session_id", None),
        }
        results = await self.run_hooks(
            "post_tool_use",
            state,
            session=session,
            tool_name=tool_name,
        )
        extra_contexts: list[dict[str, Any]] = []
        for res in results:
            extra_contexts.extend(res.get("additional_contexts", ()))
            if res["decision"] == "block":
                reason = str(
                    res.get("reason") or f"hook '{res['handler_id']}' blocked result"
                )
                blocked: dict[str, Any] = {
                    "kind": "block",
                    "feedback": [{"type": "text", "text": reason}],
                }
                if extra_contexts:
                    blocked["additionalContexts"] = extra_contexts
                return blocked
        decision = await next_fn(exec_view, result)
        if (
            extra_contexts
            and isinstance(decision, Mapping)
            and decision.get("kind") == "accept"
        ):
            merged = dict(decision)
            merged["additionalContexts"] = [
                *(merged.get("additionalContexts") or ()),
                *extra_contexts,
            ]
            return merged
        return decision

    def _on_session_event(self, session: Any, event: Any) -> None:
        if getattr(event, "type", None) != EventType.TURN_END:
            return
        if not self._hooks.stop:
            return
        payload = getattr(event, "payload", {})
        state = {
            "point": "Stop",
            "turn": payload.get("turn", 1),
            "reason": payload.get("reason", {}),
            "session_id": getattr(session, "session_id", None),
        }
        loop = asyncio.get_running_loop()
        task = loop.create_task(
            self.run_hooks(
                "stop",
                state,
                session=session,
                turn=state["turn"],
            )
        )
        self._stop_tasks.add(task)
        task.add_done_callback(self._on_stop_done)


def apply(
    ctx: Context,
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount ``ctx.hookProtocol`` on *ctx* with declarative hook config."""
    cfg = {**(config or {}), **kwargs}
    ctx.use(
        HookProtocolService,
        cfg,
        hooks_file=cfg.get("hooks_file"),
        claude_hooks_file=cfg.get("claude_hooks_file"),
    )


apply.inject = []  # type: ignore[attr-defined]

__all__ = [
    "HookDef",
    "HookPoint",
    "HookProtocolService",
    "HookSet",
    "JevHook",
    "ShellHook",
    "apply",
]
