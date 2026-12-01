"""Animas component entry point for the opt-in Jev goal verifier."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from animas import Context, EventMode

from mth_components.guards.jev_goal_verifier.verifier import (
    DEFAULT_EVIDENCE_EVENTS,
    DEFAULT_THRESHOLD,
    GoalVerifier,
)


def apply(
    ctx: Context,
    *,
    threshold: float = DEFAULT_THRESHOLD,
    evidence_events: int = DEFAULT_EVIDENCE_EVENTS,
    **kwargs: Any,
) -> None:
    """Mount the goal verifier on the ``tools/pre-execute`` waterfall."""
    if ctx.get("jev", None, strict=False) is None:
        raise RuntimeError("jev-goal-verifier: the jevo service is not mounted")
    verifier = GoalVerifier(ctx, threshold=threshold, evidence_events=evidence_events)

    async def _pre_execute(
        exec_view: dict[str, Any], next_fn: Callable[..., Any]
    ) -> Any:
        return await verifier.pre_execute(exec_view, next_fn)

    ctx.on("tools/pre-execute", _pre_execute, mode=EventMode.WATERFALL)


apply.inject = ["jev", "tools"]  # type: ignore[attr-defined]

__all__ = ["apply"]
