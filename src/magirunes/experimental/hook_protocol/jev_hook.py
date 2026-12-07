"""Standalone declarative Jev-gate hook parsing and evaluation via ``ctx.jev``."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from animas import Context

from .types import (
    HookPoint,
    clamp_point_decision,
    default_fail_decision,
    pass_decision_for,
)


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


def parse_jev_hook(
    raw: Mapping[str, Any],
    *,
    handler_id: str,
    matcher: str | None,
    fail_action: str,
) -> JevHook:
    """Parse one Magitech-native declarative Jev-gate hook definition."""
    jev_cfg = raw["jev"]
    if not isinstance(jev_cfg, Mapping) or not str(jev_cfg.get("question", "")).strip():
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


async def execute_jev_hook(
    ctx: Context,
    hook: JevHook,
    point: HookPoint,
    state: Mapping[str, Any],
    *,
    session: Any | None,
) -> dict[str, Any]:
    """Evaluate *hook* against ``ctx.jev`` (fail-closed if unavailable or errored)."""
    jev = ctx.get("jev", None, strict=False)
    pass_decision = pass_decision_for(point)
    fail_decision = default_fail_decision(point, hook.fail_action)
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
                "decision": clamp_point_decision(point, chosen, fail_decision),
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


__all__ = [
    "JevHook",
    "execute_jev_hook",
    "parse_jev_hook",
]
