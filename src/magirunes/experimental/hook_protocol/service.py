"""Magitech-native declarative hook protocol (shell + Jev-gate rules).

Supports zero-Python ``hooks.json`` rules (shell commands and declarative Jev
System-1 / Choice gates evaluated via ``ctx.jev``) across ``PreToolUse``,
``PostToolUse``, and ``Stop`` hook points, plus optional Claude ``hooks.json``
import. Logs core ``hook/invoked`` and ``hook/result`` session events and wires
into live ``tools/pre-execute``, ``tools/post-execute``, and ``session/event``
(``turn/end``) pipelines.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from animas import Context, EventMode, Service
from magimoire.session.events import EventType

HookPoint = Literal["pre_tool_use", "post_tool_use", "stop"]

_STDERR_SUMMARY_LIMIT = 240
_VALID_DECISIONS = frozenset({"allow", "accept", "deny", "ask", "block", "stop"})
_CLAUDE_POINT_MAP: dict[str, HookPoint] = {
    "PreToolUse": "pre_tool_use",
    "PostToolUse": "post_tool_use",
    "Stop": "stop",
}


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


@dataclass(frozen=True)
class JevHook:
    """A declarative Jev-gate rule evaluated via ``ctx.jev``."""

    handler_id: str
    question: str
    criteria: dict[str, str] | None = None
    threshold: float = 0.5
    matcher: str | None = None
    dialect: str = "magitech"
    fail_action: str = "deny"


HookDef = ShellHook | JevHook


@dataclass
class HookSet:
    """Collected hooks grouped by Magitech hook point."""

    pre_tool_use: list[HookDef] = field(default_factory=list)
    post_tool_use: list[HookDef] = field(default_factory=list)
    stop: list[HookDef] = field(default_factory=list)


def _matches_tool(matcher: str | None, tool_name: str | None) -> bool:
    if not matcher or matcher == "*":
        return True
    if not tool_name:
        return False
    return re.search(matcher, tool_name) is not None


def _summarize_stderr(text: str) -> str | None:
    stripped = text.strip()
    if not stripped:
        return None
    if len(stripped) <= _STDERR_SUMMARY_LIMIT:
        return stripped
    return stripped[: _STDERR_SUMMARY_LIMIT - 3] + "..."


def _default_fail_decision(point: HookPoint, fail_action: str) -> str:
    if point == "post_tool_use" and fail_action in {"deny", "ask"}:
        return "block"
    if point == "pre_tool_use" and fail_action not in {"deny", "ask"}:
        return "deny"
    return fail_action


def _clamp_point_decision(point: HookPoint, decision: str, fail_decision: str) -> str:
    if point == "pre_tool_use":
        return decision if decision in {"allow", "ask", "deny"} else fail_decision
    if point == "post_tool_use":
        return decision if decision in {"accept", "block"} else fail_decision
    return decision if decision in {"stop", "allow", "deny", "block"} else fail_decision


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
    """``ctx.hookProtocol``: Declarative shell & Jev-gate hook runner."""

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
                        parsed = self._parse_claude_entry(
                            inner,
                            our_point,
                            f"{group_idx}.{sub_idx}",
                            matcher=matcher,
                        )
                        if parsed is not None:
                            hooks.__dict__[our_point].append(parsed)
                else:
                    parsed = self._parse_claude_entry(raw, our_point, str(group_idx))
                    if parsed is not None:
                        hooks.__dict__[our_point].append(parsed)

    def _parse_claude_entry(
        self,
        raw: Any,
        point: HookPoint,
        suffix: str,
        *,
        matcher: str | None = None,
    ) -> HookDef | None:
        if not isinstance(raw, Mapping):
            return None
        if str(raw.get("type", "")).lower() != "command":
            return None
        cmd = str(raw.get("command", "")).strip()
        if not cmd:
            return None
        parts = shlex.split(cmd)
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

    def _parse_native_hook(
        self, raw: Mapping[str, Any], point: str, index: int
    ) -> HookDef:
        handler_id = str(raw.get("id") or f"{point}:{index}")
        matcher = str(raw["matcher"]) if raw.get("matcher") is not None else None
        fail_action = str(
            raw.get("fail_action", "block" if point == "post_tool_use" else "deny")
        )
        if "jev" in raw:
            jev_cfg = raw["jev"]
            if (
                not isinstance(jev_cfg, Mapping)
                or not str(jev_cfg.get("question", "")).strip()
            ):
                raise ValueError("jev hook must define non-empty 'jev.question'")
            raw_criteria = jev_cfg.get("criteria")
            criteria = (
                {str(k): str(v) for k, v in raw_criteria.items()}
                if isinstance(raw_criteria, Mapping)
                else None
            )
            return JevHook(
                handler_id=handler_id,
                question=str(jev_cfg["question"]).strip(),
                criteria=criteria,
                threshold=float(jev_cfg.get("threshold", 0.5)),
                matcher=matcher,
                fail_action=fail_action,
            )
        if "shell" not in raw:
            raise ValueError("hook must define 'shell' or 'jev'")
        cmd = str(raw["shell"]).strip()
        if not cmd:
            raise ValueError("hook shell command must be non-empty")
        parts = shlex.split(cmd)
        return ShellHook(
            handler_id=handler_id,
            command=parts[0],
            args=[*parts[1:], *[str(a) for a in raw.get("args", ())]],
            env={str(k): str(v) for k, v in raw.get("env", {}).items()},
            timeout_seconds=float(raw.get("timeout", 30.0)),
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
            if not _matches_tool(hook.matcher, tool_name):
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
            outcome = await self._execute_jev(hook, point, state, session=session)
        else:
            outcome = await self._execute_shell(hook, point, state)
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

    async def _execute_jev(
        self,
        hook: JevHook,
        point: HookPoint,
        state: Mapping[str, Any],
        *,
        session: Any | None,
    ) -> dict[str, Any]:
        jev = self.ctx.get("jev", None, strict=False)
        pass_decision = (
            "accept"
            if point == "post_tool_use"
            else ("stop" if point == "stop" else "allow")
        )
        fail_decision = _default_fail_decision(point, hook.fail_action)
        if jev is None:
            return {
                "decision": fail_decision,
                "reason": "declarative Jev hook requires ctx.jev (jev-service)",
            }
        try:
            if hook.criteria is not None:
                answer = await jev.choice(
                    state,
                    hook.question,
                    hook.criteria,
                    session=session,
                    source="hook-protocol",
                )
                chosen = str(answer.choice)
                if answer.confidence < hook.threshold:
                    return {
                        "decision": fail_decision,
                        "reason": (
                            f"Jev confidence {answer.confidence:.2f} below "
                            f"{hook.threshold:.2f} for hook '{hook.handler_id}'"
                        ),
                    }
                if chosen in {"allow", "accept", "stop"}:
                    return {"decision": pass_decision}
                return {
                    "decision": _clamp_point_decision(point, chosen, fail_decision),
                    "reason": f"Jev hook '{hook.handler_id}' selected '{chosen}'",
                }
            answers = await jev.system_one(
                state,
                {"passed": {"type": "noul", "instructions": hook.question}},
                session=session,
                source="hook-protocol",
            )
            probability = float(answers["passed"]["noul"])
        except Exception as exc:
            return {
                "decision": fail_decision,
                "reason": f"Jev hook '{hook.handler_id}' failed: {exc}",
            }

        if probability >= hook.threshold:
            return {"decision": pass_decision}
        return {
            "decision": fail_decision,
            "reason": (
                f"Jev hook '{hook.handler_id}' rejected "
                f"(probability={probability:.2f}, threshold={hook.threshold:.2f})"
            ),
        }

    async def _execute_shell(
        self,
        hook: ShellHook,
        point: HookPoint,
        state: Mapping[str, Any],
    ) -> dict[str, Any]:
        env = os.environ.copy()
        env.update(hook.env)
        env["HOOK_STATE"] = json.dumps(state, default=str)
        pass_decision = (
            "accept"
            if point == "post_tool_use"
            else ("stop" if point == "stop" else "allow")
        )
        fail_decision = _default_fail_decision(point, hook.fail_action)

        try:
            proc = await asyncio.create_subprocess_exec(
                hook.command,
                *hook.args,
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

        if parsed_out and str(parsed_out.get("decision", "")) in _VALID_DECISIONS:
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
