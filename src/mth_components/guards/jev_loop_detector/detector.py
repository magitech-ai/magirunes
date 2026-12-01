"""Detect unproductive tool-call loops with a Jev ``Noul`` question.

Consumes ``ctx.jev`` on ``tools/post-execute``. Complements the deterministic
exact-repeat guard: where that guard catches byte-identical calls, this one
asks whether a *sequence of different calls* is making progress. It is purely
advisory -- tool results are never rewritten or blocked. When Jev judges the
agent stuck, a sourced user message is appended to ``additionalContexts`` so
the next model step sees the nudge.

Every call is audited by ``ctx.jev`` as a ``plugin:jev_service/decision`` record.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from magitech_harness.llm.message import create_user_message

DEFAULT_THRESHOLD = 0.7
DEFAULT_MIN_CALLS = 3
DEFAULT_WINDOW = 5
RESULT_PREVIEW_CHARS = 500

INSTRUCTIONS = (
    "These are the most recent tool calls made by a coding agent and short "
    "previews of their results. Is the agent stuck in an unproductive loop "
    "rather than making progress toward its task?"
)


def summarize_content(content: Any) -> str:
    """Condense a tool result's text blocks into a short preview."""
    if not isinstance(content, Sequence) or isinstance(content, (str, bytes)):
        return ""
    text = " ".join(
        str(block.get("text", ""))
        for block in content
        if isinstance(block, Mapping) and block.get("type") == "text"
    )
    return text[:RESULT_PREVIEW_CHARS]


class LoopDetector:
    """Per-agent sliding window of recent calls, judged by Jev."""

    def __init__(
        self,
        ctx: Any,
        *,
        threshold: float = DEFAULT_THRESHOLD,
        min_calls: int = DEFAULT_MIN_CALLS,
        window: int = DEFAULT_WINDOW,
    ) -> None:
        self.ctx = ctx
        self.threshold = threshold
        self.min_calls = min_calls
        self.window = window
        self._history: dict[Any, deque[dict[str, Any]]] = {}

    async def post_execute(
        self, exec_view: Any, result: Any, next_fn: Callable[..., Any]
    ) -> Any:
        """Record the call, then nudge only when Jev confirms a loop."""
        decision = await next_fn(exec_view, result)
        if not isinstance(exec_view, dict) or not isinstance(decision, dict):
            return decision
        agent = exec_view.get("agent")
        if agent is None:
            return decision
        calls = self._history.setdefault(agent, deque(maxlen=self.window))
        calls.append(
            {
                "tool": exec_view.get("name", ""),
                "arguments": exec_view.get("arguments", {}),
                "result": summarize_content(decision.get("content")),
            }
        )
        if len(calls) < self.min_calls:
            return decision
        jev = self.ctx.get("jev", None, strict=True)
        try:
            answers = await jev.system_one(
                {"recent_calls": list(calls)},
                {"stuck": {"type": "noul", "instructions": INSTRUCTIONS}},
                session=getattr(agent, "session", None),
                source="jev-loop-detector",
            )
            probability = float(answers["stuck"]["noul"])
        except Exception:
            return decision
        if probability < self.threshold:
            return decision
        contexts = list(decision.get("additionalContexts") or [])
        contexts.append(
            create_user_message(
                content=[
                    {
                        "type": "text",
                        "text": (
                            "You may be stuck in an unproductive tool-call loop. "
                            "Review the last results and try a different approach "
                            "or report what is blocking you."
                        ),
                    }
                ],
                source={
                    "kind": "jev-loop-detector",
                    "form": "notice",
                    "summary": "unproductive loop detected",
                },
            )
        )
        return {**decision, "additionalContexts": contexts}


__all__ = [
    "DEFAULT_MIN_CALLS",
    "DEFAULT_THRESHOLD",
    "DEFAULT_WINDOW",
    "INSTRUCTIONS",
    "LoopDetector",
    "summarize_content",
]
