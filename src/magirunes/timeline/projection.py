"""Timeline task tree projection across turns, tools, subagents, team, and todos."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from magimoire.session.events import SessionEvent
from magimoire.session.projection_registry import ProjectionDefinition, WireView
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

TIMELINE_ANNOTATION_RECORD_TYPE = "plugin:timeline/annotation"


class _TaskNodeModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    status: str
    parent: str | None = None
    kind: str = "task"
    seq: int = 0


class _AnnotationModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    seq: int
    text: str
    task_id: str | None = Field(default=None, alias="taskId")
    timestamp: float | None = None


class _TimelineStateModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tasks: dict[str, _TaskNodeModel]
    order: list[str]
    current_turn_id: str | None
    annotations: list[_AnnotationModel]
    active_tree_id: str


class _TimelineTreeViewModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    description: str
    tasks: list[dict[str, Any]]


class _TimelineViewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    active_tree_id: str = Field(alias="activeTreeId")
    trees: list[_TimelineTreeViewModel]
    annotations: list[dict[str, Any]]


_STATE_ADAPTER: TypeAdapter[_TimelineStateModel] = TypeAdapter(_TimelineStateModel)
_VIEW_ADAPTER: TypeAdapter[_TimelineViewModel] = TypeAdapter(_TimelineViewModel)


def validate_timeline_state(value: Any) -> dict[str, Any]:
    """Validate serialized ``timeline`` projection state."""
    return _STATE_ADAPTER.validate_python(value).model_dump(by_alias=True)


def validate_timeline_view(value: Any) -> dict[str, Any]:
    """Validate the wire view emitted for ``timeline``."""
    return _VIEW_ADAPTER.validate_python(value).model_dump(by_alias=True)


def _init_timeline(_events: Any, _inherited_count: int) -> dict[str, Any]:
    return {
        "tasks": {},
        "order": [],
        "current_turn_id": None,
        "annotations": [],
        "active_tree_id": "session",
    }


def _upsert_task(
    tasks: dict[str, Any],
    order: list[str],
    task_id: str,
    *,
    title: str,
    status: str,
    parent: str | None,
    kind: str,
    seq: int,
) -> tuple[dict[str, Any], list[str]]:
    next_tasks = dict(tasks)
    next_order = list(order)
    if task_id not in next_tasks:
        next_order.append(task_id)
    next_tasks[task_id] = {
        "id": task_id,
        "title": title,
        "status": status,
        "parent": parent,
        "kind": kind,
        "seq": seq,
    }
    return next_tasks, next_order


def _apply_turn_event(state: dict[str, Any], event: SessionEvent) -> dict[str, Any]:
    payload = event.payload
    tasks = state["tasks"]
    current_turn = state["current_turn_id"]
    if event.type == "turn/start":
        turn_num = payload.get("turn")
        if isinstance(turn_num, int) and not isinstance(turn_num, bool):
            turn_id = f"turn-{turn_num}"
            next_tasks, next_order = _upsert_task(
                tasks,
                state["order"],
                turn_id,
                title=f"Turn {turn_num}",
                status="in_progress",
                parent=None,
                kind="turn",
                seq=event.seq,
            )
            return {
                **state,
                "tasks": next_tasks,
                "order": next_order,
                "current_turn_id": turn_id,
            }
    if (
        event.type == "turn/end"
        and isinstance(current_turn, str)
        and current_turn in tasks
    ):
        existing = dict(tasks[current_turn])
        existing["status"] = "completed"
        return {**state, "tasks": {**tasks, current_turn: existing}}
    return state


def _apply_tool_event(state: dict[str, Any], event: SessionEvent) -> dict[str, Any]:
    payload = event.payload
    tasks = state["tasks"]
    if event.type == "tool/call":
        call_id = payload.get("callId")
        tool_name = payload.get("name")
        if isinstance(call_id, str) and call_id and isinstance(tool_name, str):
            next_tasks, next_order = _upsert_task(
                tasks,
                state["order"],
                f"tool:{call_id}",
                title=f"Tool: {tool_name}",
                status="in_progress",
                parent=state["current_turn_id"],
                kind="tool",
                seq=event.seq,
            )
            return {**state, "tasks": next_tasks, "order": next_order}
    if event.type == "tool/result":
        msg = payload.get("message")
        if isinstance(msg, Mapping):
            call_id = msg.get("toolCallId")
            key = f"tool:{call_id}" if isinstance(call_id, str) else ""
            if key in tasks:
                existing = dict(tasks[key])
                existing["status"] = (
                    "failed" if bool(msg.get("isError")) else "completed"
                )
                return {**state, "tasks": {**tasks, key: existing}}
    return state


def _apply_subagent_and_team(
    state: dict[str, Any], event: SessionEvent
) -> dict[str, Any]:
    payload = event.payload
    tasks = state["tasks"]
    current_turn = state["current_turn_id"]
    if event.type == "subagent/descriptor":
        agent_id = payload.get("agentId") or payload.get("id")
        role = payload.get("role") or payload.get("name") or agent_id
        if isinstance(agent_id, str) and agent_id:
            next_tasks, next_order = _upsert_task(
                tasks,
                state["order"],
                f"subagent:{agent_id}",
                title=f"Subagent: {role}",
                status="in_progress",
                parent=current_turn,
                kind="subagent",
                seq=event.seq,
            )
            return {**state, "tasks": next_tasks, "order": next_order}
    if event.type == "subagent/end":
        agent_id = payload.get("agentId") or payload.get("id")
        key = f"subagent:{agent_id}" if isinstance(agent_id, str) else ""
        if key in tasks:
            existing = dict(tasks[key])
            existing["status"] = (
                "failed" if payload.get("status") == "error" else "completed"
            )
            return {**state, "tasks": {**tasks, key: existing}}
    if event.type == "team/task":
        raw_id = payload.get("taskId") or payload.get("id")
        if isinstance(raw_id, str) and raw_id:
            title = str(payload.get("subject") or payload.get("title") or raw_id)
            status = str(payload.get("status") or "pending")
            parent = payload.get("parent")
            parent_ref = (
                f"team:{parent}" if isinstance(parent, str) and parent else current_turn
            )
            next_tasks, next_order = _upsert_task(
                tasks,
                state["order"],
                f"team:{raw_id}",
                title=title,
                status=status,
                parent=parent_ref,
                kind="team_task",
                seq=event.seq,
            )
            return {**state, "tasks": next_tasks, "order": next_order}
    return state


def _apply_todo_or_annotation(
    state: dict[str, Any], event: SessionEvent
) -> dict[str, Any]:
    payload = event.payload
    if event.type == "todo/write":
        raw_items = payload.get("items")
        if isinstance(raw_items, list):
            next_tasks = dict(state["tasks"])
            next_order = list(state["order"])
            for idx, item in enumerate(raw_items):
                if not isinstance(item, Mapping):
                    continue
                item_id = str(item.get("id") or f"todo-{event.seq}-{idx}")
                title = str(item.get("content") or item.get("title") or item_id)
                status = str(item.get("status") or "pending")
                next_tasks, next_order = _upsert_task(
                    next_tasks,
                    next_order,
                    f"todo:{item_id}",
                    title=title,
                    status=status,
                    parent=state["current_turn_id"],
                    kind="todo",
                    seq=event.seq,
                )
            return {**state, "tasks": next_tasks, "order": next_order}
    if event.type == TIMELINE_ANNOTATION_RECORD_TYPE:
        text = payload.get("text")
        if isinstance(text, str) and text.strip():
            raw_task_id = payload.get("taskId")
            note = {
                "seq": event.seq,
                "text": text.strip(),
                "taskId": str(raw_task_id) if isinstance(raw_task_id, str) else None,
                "timestamp": event.timestamp,
            }
            return {**state, "annotations": [*state["annotations"], note]}
    return state


def _apply_timeline(state: dict[str, Any], event: SessionEvent) -> dict[str, Any]:
    if event.type in ("turn/start", "turn/end"):
        return _apply_turn_event(state, event)
    if event.type in ("tool/call", "tool/result"):
        return _apply_tool_event(state, event)
    if event.type in ("subagent/descriptor", "subagent/end", "team/task"):
        return _apply_subagent_and_team(state, event)
    if event.type in ("todo/write", TIMELINE_ANNOTATION_RECORD_TYPE):
        return _apply_todo_or_annotation(state, event)
    return state


def _timeline_view(state: dict[str, Any]) -> dict[str, Any]:
    task_list = [state["tasks"][tid] for tid in state["order"] if tid in state["tasks"]]
    trees = (
        [
            {
                "id": state["active_tree_id"],
                "title": "Execution Timeline",
                "description": f"{len(task_list)} task node(s)",
                "tasks": task_list,
            }
        ]
        if task_list or state["annotations"]
        else []
    )
    return {
        "activeTreeId": state["active_tree_id"],
        "trees": trees,
        "annotations": list(state["annotations"]),
    }


TIMELINE_PROJECTION: ProjectionDefinition[dict[str, Any]] = ProjectionDefinition(
    key="timeline",
    state_schema=validate_timeline_state,
    init=_init_timeline,
    apply=_apply_timeline,
    wire=WireView(
        view_schema=validate_timeline_view,
        view=_timeline_view,
        summary=False,
    ),
    state_version=1,
)

__all__ = [
    "TIMELINE_ANNOTATION_RECORD_TYPE",
    "TIMELINE_PROJECTION",
    "validate_timeline_state",
    "validate_timeline_view",
]
