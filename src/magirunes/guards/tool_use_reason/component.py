"""tool_use_reason guard: soft, toggleable model-authored reason on tool calls.

Implements D-030 (magimoire ADR): every model-visible tool schema carries the
reserved required `tool_use_reason` field. The guard injects it by replacing
each definition's parameters (never mutating in place — define_tool's
validation wrapper closes over the original compiled-parameters object, so
in-place mutation would make validation itself demand the stripped field),
captures and strips it on the tools/pre-execute waterfall for both dispatch
shapes (pipeline exec_view; single-call ToolCallData incl. the workflow
{"args": [{...}]} wrapper form), and nudges via tools/post-execute when the
reason is missing or blank. Enforcement is soft: calls always proceed.
Disposing the returned disposer unregisters the hooks and restores every
definition's original parameters object.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from typing import Any

from animas import Context, EventMode

from magimoire.llm.message import create_user_message
from magimoire.llm.values import deep_freeze

FIELD = "tool_use_reason"
DESCRIPTION = "One sentence explaining why you are reaching for this tool."
NUDGE = (
    "Note: this tool call proceeded without a tool_use_reason. "
    "A one-sentence `tool_use_reason` explaining why you're reaching "
    "for this tool is required on every tool call."
)


def _compliant(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _extract(arguments: Any) -> tuple[str | None, Any]:
    """Return (reason, arguments-without-reason) preserving the call shape."""
    if not isinstance(arguments, Mapping):
        return None, arguments
    stripped = dict(arguments)
    raw = stripped.pop(FIELD, None)
    if raw is None:
        inner = stripped.get("args")
        if (
            isinstance(inner, list)
            and len(inner) == 1
            and isinstance(inner[0], Mapping)
            and FIELD in inner[0]
        ):
            inner_copy = dict(inner[0])
            raw = inner_copy.pop(FIELD)
            stripped["args"] = [inner_copy]
    return _compliant(raw), stripped


def apply(ctx: Context, **kwargs: Any) -> Callable[[], None]:
    """Mount the tool_use_reason guard; returns a disposer that restores all state."""
    tools_svc = ctx.get("tools", None, strict=False)
    if tools_svc is None:
        raise RuntimeError("tool-use-reason: the tools service is not mounted")

    snapshots: dict[int, tuple[Any, dict[str, Any]]] = {}
    by_call: dict[str, str | None] = {}

    def _inject(definition: Any) -> None:
        if not isinstance(definition, dict):
            return
        params = definition.get("parameters")
        if not isinstance(params, dict) or params.get("type", "object") != "object":
            return
        props = params.get("properties")
        if not isinstance(props, dict) or FIELD in props:
            return
        # REPLACE parameters with an injected copy; never mutate in place.
        # define_tool's validation wrapper closes over the original
        # compiled_params object (which initially aliases
        # definition["parameters"]) — mutating it would make validation
        # itself require tool_use_reason after the pre-execute hook strips it.
        snapshots[id(definition)] = (definition, params)
        new_params = copy.deepcopy(params)
        new_props = new_params["properties"]
        new_props[FIELD] = {"type": "string", "description": DESCRIPTION}
        required = new_params.get("required")
        if isinstance(required, list):
            if FIELD not in required:
                required.append(FIELD)
        elif required is None:
            new_params["required"] = [FIELD]
        definition["parameters"] = new_params

    def _sweep() -> None:
        for definition in tools_svc.definitions():
            _inject(definition)

    async def _on_change(*_args: Any) -> None:
        _sweep()

    async def _pre(payload: Any, next_fn: Callable[..., Any]) -> Any:
        if isinstance(payload, dict) and "callId" in payload and "arguments" in payload:
            reason, stripped = _extract(payload.get("arguments"))
            payload["toolUseReason"] = reason
            payload["arguments"] = deep_freeze(stripped)
            by_call[str(payload["callId"])] = reason
            return await next_fn(payload)
        arguments = getattr(payload, "arguments", None)
        if isinstance(arguments, Mapping):
            reason, stripped = _extract(arguments)
            payload.arguments = stripped
            by_call[str(getattr(payload, "call_id", ""))] = reason
        return await next_fn(payload)

    async def _post(first: Any, second: Any, next_fn: Callable[..., Any]) -> Any:
        if isinstance(first, dict) and "callId" in first:
            decision = await next_fn(first, second)
            reason = first.get(
                "toolUseReason", by_call.pop(str(first.get("callId")), None)
            )
            if reason is None and isinstance(decision, dict):
                contexts = list(decision.get("additionalContexts") or [])
                contexts.append(
                    create_user_message(
                        content=[{"type": "text", "text": NUDGE}],
                        source={
                            "kind": "tool-use-reason",
                            "form": "notice",
                            "summary": str(first.get("name", "")),
                        },
                    )
                )
                decision = dict(decision)
                decision["additionalContexts"] = contexts
            return decision
        result = await next_fn(first, second)
        reason = by_call.pop(str(getattr(second, "call_id", "")), None)
        if reason is None:
            content = getattr(result, "content", None)
            if isinstance(content, str):
                result.content = f"{content}\n{NUDGE}"
            elif isinstance(result, str):
                result = f"{result}\n{NUDGE}"
        return result

    _sweep()
    disposers = [
        ctx.on("tools/change", _on_change),
        ctx.on("tools/pre-execute", _pre, mode=EventMode.WATERFALL),
        ctx.on("tools/post-execute", _post, mode=EventMode.WATERFALL),
    ]

    def dispose() -> None:
        # ctx.on disposers are idempotent (animas events), safe to call twice.
        for dispose_fn in disposers:
            dispose_fn()
        for definition, original in snapshots.values():
            definition["parameters"] = original
        snapshots.clear()
        by_call.clear()

    return dispose


apply.inject = ["tools"]  # type: ignore[attr-defined]

__all__ = ["apply"]
