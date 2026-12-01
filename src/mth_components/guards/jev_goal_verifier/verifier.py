"""Verify goal completion claims with a Jev ``Noul`` question.

Consumes ``ctx.jev`` on ``tools/pre-execute``. Intercepts only
``update_goal(action="complete")`` calls and asks whether the session evidence
actually supports the stated objective. A confident yes lets the call through;
a doubtful answer -- or a Jev failure -- escalates to the harness approval
service via an ``ask`` decision, so a human confirms the completion claim.

Every call is audited by ``ctx.jev`` as a ``plugin:jev_service/decision`` record.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

DEFAULT_THRESHOLD = 0.7
DEFAULT_EVIDENCE_EVENTS = 12
EVIDENCE_CHARS = 4000
GOAL_TOOL = "update_goal"

INSTRUCTIONS = (
    "A coding agent claims the stated objective is complete. Given only the "
    "evidence below, is the objective actually achieved? Only count concrete "
    "results that show the objective was met; plans and narration are not evidence."
)


def text_of(content: Any) -> str:
    """Join text blocks from a message-like payload."""
    if not isinstance(content, Sequence) or isinstance(content, (str, bytes)):
        return ""
    return " ".join(
        str(block.get("text", ""))
        for block in content
        if isinstance(block, Mapping) and block.get("type") == "text"
    )


def objective_of(agent: Any, ctx: Any) -> str:
    """Read the objective from the goal service, or fall back to session events."""
    goals = ctx.get("goal", None, strict=False)
    if goals is not None:
        try:
            view = goals.get(agent)
        except Exception:
            view = None
        if view is not None:
            objective = getattr(view, "objective", "")
            if isinstance(objective, str) and objective:
                return objective
    session = getattr(agent, "session", None)
    events = getattr(session, "events", None) or []
    for event in reversed(list(events)):
        if getattr(event, "type", None) != "goal/change":
            continue
        payload = event.payload or {}
        goal = payload.get("goal")
        if isinstance(goal, Mapping) and isinstance(goal.get("objective"), str):
            return str(goal["objective"])
    return "the agent's stated objective"


def evidence_of(agent: Any, limit: int) -> list[str]:
    """Condense the most recent model-visible events into evidence strings."""
    session = getattr(agent, "session", None)
    events = getattr(session, "events", None) or []
    kinds = {"user/message", "assistant/message", "tool/result"}
    evidence: list[str] = []
    for event in reversed(list(events)):
        if getattr(event, "type", None) not in kinds:
            continue
        payload = event.payload or {}
        message = payload.get("message", payload)
        text = text_of(message.get("content") if isinstance(message, Mapping) else None)
        if text:
            evidence.append(f"{event.type}: {text[:EVIDENCE_CHARS]}")
            if len(evidence) >= limit:
                break
    return list(reversed(evidence))


class GoalVerifier:
    """Pre-execute verifier backed by ``ctx.jev``."""

    def __init__(
        self,
        ctx: Any,
        *,
        threshold: float = DEFAULT_THRESHOLD,
        evidence_events: int = DEFAULT_EVIDENCE_EVENTS,
    ) -> None:
        self.ctx = ctx
        self.threshold = threshold
        self.evidence_events = evidence_events

    async def pre_execute(
        self, exec_view: dict[str, Any], next_fn: Callable[..., Any]
    ) -> Any:
        """Escalate a completion claim unless Jev is confident it is achieved."""
        if (
            exec_view.get("name") != GOAL_TOOL
            or exec_view.get("arguments", {}).get("action") != "complete"
        ):
            return await next_fn(exec_view)
        agent = exec_view.get("agent")
        if agent is None:
            return {"kind": "ask", "reason": "jev goal verifier has no agent"}
        jev = self.ctx.get("jev", None, strict=True)
        state = {
            "objective": objective_of(agent, self.ctx),
            "evidence": evidence_of(agent, self.evidence_events),
        }
        try:
            answers = await jev.system_one(
                state,
                {"achieved": {"type": "noul", "instructions": INSTRUCTIONS}},
                session=getattr(agent, "session", None),
                source="jev-goal-verifier",
            )
            probability = float(answers["achieved"]["noul"])
        except Exception:
            return {"kind": "ask", "reason": "jev goal verifier unavailable"}
        if probability < self.threshold:
            return {
                "kind": "ask",
                "reason": "jev goal verifier requires confirmation of completion",
            }
        return await next_fn(exec_view)


__all__ = [
    "DEFAULT_EVIDENCE_EVENTS",
    "DEFAULT_THRESHOLD",
    "GOAL_TOOL",
    "INSTRUCTIONS",
    "GoalVerifier",
    "evidence_of",
    "objective_of",
    "text_of",
]
