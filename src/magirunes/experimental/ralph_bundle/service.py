"""Standalone Ralph iterative loop service composing with ``GoalService``."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from animas import Context, Service
from magimoire.goal.service import GoalService
from magimoire.goal.types import GoalRef, GoalView
from magimoire.tools.schema import ToolArgsError, define_tool

DEFAULT_COMPLETION_PROMISE = "<promise>COMPLETE</promise>"
DEFAULT_MAX_ITERATIONS = 25


@dataclass(frozen=True)
class _LoopMeta:
    completion_promise: str
    max_iterations: int


def _goal_dict(view: GoalView, meta: _LoopMeta | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": view.id,
        "revision": view.revision,
        "objective": view.objective,
        "phase": view.phase,
        "roundsStarted": view.rounds_started,
        "maxIterations": view.max_goal_rounds,
        "activation": view.activation,
    }
    if view.blocked_reason is not None:
        data["blockedReason"] = {
            "code": view.blocked_reason.code,
            "message": view.blocked_reason.message,
        }
    if meta is not None:
        data["completionPromise"] = meta.completion_promise
    return data


def _extract_assistant_text(message: Mapping[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, Mapping) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return ""


class RalphService(Service):
    """``ctx.ralph``: Standalone session Ralph loop over ``ctx.goals``."""

    provide = "ralph"
    inject: ClassVar[list[str]] = ["goals"]

    def __init__(
        self,
        ctx: Context,
        config: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(ctx, "ralph")
        cfg = dict(config or {})
        self.default_max_iterations = int(
            cfg.get("max_iterations", DEFAULT_MAX_ITERATIONS)
        )
        raw_promise = cfg.get("completion_promise", DEFAULT_COMPLETION_PROMISE)
        self.default_completion_promise = (
            str(raw_promise) if raw_promise is not None else ""
        )
        self._loops: dict[str, _LoopMeta] = {}
        self._unsub: Callable[[], Any] | None = None

    async def init(self) -> Callable[[], None]:
        """Subscribe to assistant completion promises and register ``ralph`` tool."""
        self._unsub = self.ctx.on("session/event", self._on_session_event)
        tool_disposer = self._register_tool()

        def dispose() -> None:
            if self._unsub is not None:
                self._unsub()
                self._unsub = None
            if tool_disposer is not None:
                tool_disposer()

        return dispose

    def _goals(self) -> GoalService:
        goals = self.ctx.get("goals", None, strict=False)
        if goals is None:
            raise RuntimeError("ralph-bundle requires ctx.goals (GoalService)")
        return goals  # type: ignore[no-any-return]

    def _session_key(self, agent: Any) -> str:
        session = getattr(agent, "session", None)
        sid = getattr(session, "session_id", None)
        return str(sid) if sid is not None else str(id(agent))

    def start(
        self,
        agent: Any,
        objective: str,
        *,
        max_iterations: int | None = None,
        completion_promise: str | None = None,
    ) -> dict[str, Any]:
        """Create and arm a standalone Ralph loop goal for *agent*."""
        rounds = (
            self.default_max_iterations if max_iterations is None else max_iterations
        )
        promise = (
            self.default_completion_promise
            if completion_promise is None
            else completion_promise
        )
        view = self._goals().create(agent, objective, max_goal_rounds=rounds)
        meta = _LoopMeta(completion_promise=promise, max_iterations=rounds)
        self._loops[self._session_key(agent)] = meta
        return {"goal": _goal_dict(view, meta)}

    def status(self, agent: Any) -> dict[str, Any]:
        """Return current Ralph goal state for *agent*."""
        view = self._goals().get(agent)
        if view is None:
            return {"goal": None}
        return {"goal": _goal_dict(view, self._loops.get(self._session_key(agent)))}

    def pause(self, agent: Any) -> dict[str, Any]:
        """Pause *agent*'s active Ralph goal."""
        goals = self._goals()
        view = goals.get(agent)
        if view is None:
            raise ValueError("no current Ralph goal to pause")
        updated = goals.pause(agent, GoalRef(id=view.id, revision=view.revision))
        return {"goal": _goal_dict(updated, self._loops.get(self._session_key(agent)))}

    def resume(self, agent: Any) -> dict[str, Any]:
        """Resume *agent*'s paused/blocked Ralph goal."""
        goals = self._goals()
        view = goals.get(agent)
        if view is None:
            raise ValueError("no current Ralph goal to resume")
        updated = goals.resume(agent, GoalRef(id=view.id, revision=view.revision))
        return {"goal": _goal_dict(updated, self._loops.get(self._session_key(agent)))}

    def complete(self, agent: Any) -> dict[str, Any]:
        """Complete *agent*'s current Ralph goal."""
        goals = self._goals()
        view = goals.get(agent)
        if view is None:
            raise ValueError("no current Ralph goal to complete")
        updated = goals.complete(agent, GoalRef(id=view.id, revision=view.revision))
        return {"goal": _goal_dict(updated, self._loops.get(self._session_key(agent)))}

    def cancel(self, agent: Any) -> dict[str, Any]:
        """Clear and disarm *agent*'s current Ralph goal."""
        goals = self._goals()
        view = goals.get(agent)
        if view is None:
            return {"cleared": False}
        tombstone = goals.clear(agent, GoalRef(id=view.id, revision=view.revision))
        self._loops.pop(self._session_key(agent), None)
        return {"cleared": True, "id": tombstone.id, "revision": tombstone.revision}

    def _on_session_event(self, session: Any, event: Any) -> None:
        if getattr(event, "type", None) != "assistant/message":
            return
        meta = self._loops.get(str(getattr(session, "session_id", "")))
        if meta is None or not meta.completion_promise:
            return
        msg = getattr(event, "payload", {}).get("message")
        if not isinstance(msg, Mapping):
            return
        if meta.completion_promise not in _extract_assistant_text(msg):
            return
        agents = self.ctx.get("agents", None, strict=False)
        if agents is None:
            return
        for agent in list(agents.list()):
            if getattr(agent, "session", None) is session:
                goals = self._goals()
                current = goals.get(agent)
                if current is not None and current.phase != "complete":
                    ref = GoalRef(id=current.id, revision=current.revision)
                    asyncio.get_running_loop().call_soon(goals.complete, agent, ref)
                break

    def _register_tool(self) -> Callable[[], None] | None:
        tools = self.ctx.get("tools", None, strict=False)
        if tools is None:
            return None

        async def _execute(
            args: dict[str, Any], exec_view: dict[str, Any] | None = None
        ) -> dict[str, Any]:
            agent = (exec_view or {}).get("agent")
            if agent is None:
                raise ToolArgsError(["ralph tool requires an active agent context"])
            action = str(args["action"])
            if action == "start":
                objective = str(args.get("objective", "")).strip()
                if not objective:
                    raise ToolArgsError(["start action requires a non-empty objective"])
                return self.start(
                    agent,
                    objective,
                    max_iterations=args.get("max_iterations"),
                    completion_promise=args.get("completion_promise"),
                )
            dispatch = {
                "status": self.status,
                "pause": self.pause,
                "resume": self.resume,
                "complete": self.complete,
                "cancel": self.cancel,
            }
            return dispatch[action](agent)

        tool = define_tool(
            name="ralph",
            description=(
                "Manage a standalone Ralph iterative loop backed by session goals "
                "and completion promises."
            ),
            parameters={
                "action": {
                    "type": "string",
                    "required": True,
                    "enum": [
                        "status",
                        "start",
                        "pause",
                        "resume",
                        "complete",
                        "cancel",
                    ],
                },
                "objective": {"type": "string"},
                "max_iterations": {"type": "integer"},
                "completion_promise": {"type": "string"},
            },
            output={
                "schema": {"type": "object", "additionalProperties": True},
                "render": lambda _args, value: [
                    {"type": "text", "text": json.dumps(value, default=str)}
                ],
            },
            execute=_execute,
        )
        return tools.register(tool)  # type: ignore[no-any-return]


def apply(
    ctx: Context,
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount ``ctx.ralph`` on *ctx*."""
    cfg = {**(config or {}), **kwargs}
    ctx.use(RalphService, cfg)


apply.inject = ["goals"]  # type: ignore[attr-defined]

__all__ = [
    "DEFAULT_COMPLETION_PROMISE",
    "DEFAULT_MAX_ITERATIONS",
    "RalphService",
    "apply",
]
