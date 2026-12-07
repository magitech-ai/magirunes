"""Shared declarative hook protocol types and decision normalization."""

from __future__ import annotations

import re
from typing import Literal

HookPoint = Literal["pre_tool_use", "post_tool_use", "stop"]

VALID_DECISIONS = frozenset({"allow", "accept", "deny", "ask", "block", "stop"})


def matches_tool(matcher: str | None, tool_name: str | None) -> bool:
    """Return True when *tool_name* matches *matcher* (regex or wildcard)."""
    if not matcher or matcher == "*":
        return True
    if not tool_name:
        return False
    return re.search(matcher, tool_name) is not None


def pass_decision_for(point: HookPoint) -> str:
    """Return the canonical passing decision string for *point*."""
    if point == "post_tool_use":
        return "accept"
    if point == "stop":
        return "stop"
    return "allow"


def default_fail_decision(point: HookPoint, fail_action: str) -> str:
    """Normalize *fail_action* to a valid fail-closed decision for *point*."""
    if point == "post_tool_use" and fail_action in {"deny", "ask"}:
        return "block"
    if point == "pre_tool_use" and fail_action not in {"deny", "ask"}:
        return "deny"
    return fail_action


def clamp_point_decision(point: HookPoint, decision: str, fail_decision: str) -> str:
    """Clamp *decision* to values legal for *point*, failing closed otherwise."""
    if point == "pre_tool_use":
        return decision if decision in {"allow", "ask", "deny"} else fail_decision
    if point == "post_tool_use":
        return decision if decision in {"accept", "block"} else fail_decision
    return decision if decision in {"stop", "allow", "deny", "block"} else fail_decision


__all__ = [
    "VALID_DECISIONS",
    "HookPoint",
    "clamp_point_decision",
    "default_fail_decision",
    "matches_tool",
    "pass_decision_for",
]
