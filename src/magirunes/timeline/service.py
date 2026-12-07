"""Timeline service (``ctx.timeline``): task tree projection, annotations, and tools."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, ClassVar

from animas import Context, Disposer, Service
from magimoire.session.projection_registry import (
    ProjectionHandle,
    SessionProjectionRegistry,
)
from magimoire.session.store import Session
from magimoire.tools.schema import ToolArgsError, define_tool

from .projection import (
    TIMELINE_ANNOTATION_RECORD_TYPE,
    TIMELINE_PROJECTION,
    _timeline_view,
)


class TimelineService(Service):
    """Manage timeline task tree projection, annotations, and tools."""

    provide = "timeline"
    inject: ClassVar[list[str]] = ["sessionProjections"]

    def __init__(self, ctx: Context, config: Mapping[str, Any] | None = None) -> None:
        del config
        registry = ctx.get("sessionProjections", None, strict=False)
        if not isinstance(registry, SessionProjectionRegistry):
            raise RuntimeError("timeline requires the sessionProjections service")
        super().__init__(ctx, "timeline")
        self._handle: ProjectionHandle[dict[str, Any]] = registry.register(
            TIMELINE_PROJECTION
        )
        self._tool_disposers: list[Disposer] = []
        tools = ctx.get("tools", None, strict=False)
        if tools is not None:
            self._register_tools(tools)
        ctx.effect(lambda: self.dispose, label="timeline lifecycle")

    def dispose(self) -> None:
        """Unregister registered timeline tools and projection handle."""
        for off in self._tool_disposers:
            off()
        self._tool_disposers.clear()
        self._handle.dispose()

    def view(self, session: Session) -> dict[str, Any]:
        """Return the projected timeline task tree and annotations for *session*."""
        state = self._handle.state_of(session)
        wire = _timeline_view(state)
        return {
            "sessionId": session.id,
            **wire,
        }

    def annotate(
        self,
        session: Session,
        text: str,
        *,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        """Append a durable timeline annotation record to *session*."""
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("annotation text must be non-empty")
        clean_task_id = (
            task_id.strip() if isinstance(task_id, str) and task_id.strip() else None
        )
        seq = session.append_plugin_record(
            TIMELINE_ANNOTATION_RECORD_TYPE,
            {
                "text": cleaned,
                "taskId": clean_task_id,
            },
        )
        return {
            "seq": seq,
            "sessionId": session.id,
            "text": cleaned,
            "taskId": clean_task_id,
        }

    def _register_tools(self, tools: Any) -> None:
        async def _read_tool(_args: dict[str, Any], run_ctx: Any) -> str:
            session = run_ctx.get("session") if isinstance(run_ctx, dict) else None
            if not isinstance(session, Session):
                raise RuntimeError("timeline_tree requires an active session")
            return json.dumps(self.view(session))

        async def _annotate_tool(args: dict[str, Any], run_ctx: Any) -> str:
            session = run_ctx.get("session") if isinstance(run_ctx, dict) else None
            if not isinstance(session, Session):
                raise RuntimeError("timeline_annotate requires an active session")
            text = args.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ToolArgsError(["text must be a non-empty string"])
            raw_task_id = args.get("taskId")
            task_id = raw_task_id if isinstance(raw_task_id, str) else None
            return json.dumps(self.annotate(session, text, task_id=task_id))

        self._tool_disposers.append(
            tools.register(
                define_tool(
                    name="timeline_tree",
                    description=(
                        "Read the current session's hierarchical timeline task tree "
                        "and annotations."
                    ),
                    parameters={},
                    output={
                        "schema": {"type": "string"},
                        "render": lambda _args, value: [
                            {"type": "text", "text": str(value)}
                        ],
                    },
                    execute=_read_tool,
                    presentCall=lambda args: {
                        "card": "generic",
                        "title": "Read timeline tree",
                        "kind": "read",
                        "rawInput": args,
                    },
                )
            )
        )
        self._tool_disposers.append(
            tools.register(
                define_tool(
                    name="timeline_annotate",
                    description=(
                        "Record an annotation note on the current session's timeline."
                    ),
                    parameters={
                        "text": {
                            "type": "string",
                            "required": True,
                            "description": "Annotation text",
                        },
                        "taskId": {
                            "type": "string",
                            "description": "Optional timeline task node id",
                        },
                    },
                    output={
                        "schema": {"type": "string"},
                        "render": lambda _args, value: [
                            {"type": "text", "text": str(value)}
                        ],
                    },
                    execute=_annotate_tool,
                    presentCall=lambda args: {
                        "card": "generic",
                        "title": "Annotate timeline",
                        "kind": "other",
                        "rawInput": args,
                    },
                )
            )
        )


__all__ = ["TimelineService"]
