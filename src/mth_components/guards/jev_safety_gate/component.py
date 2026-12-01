"""Animas component entry point for the opt-in Jev safety gate."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from animas import Context, EventMode

from mth_components.guards.jev_safety_gate.gate import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    JevSafetyGate,
)


def apply(
    ctx: Context,
    *,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    **kwargs: Any,
) -> None:
    """Mount the safety gate on the ``tools/pre-execute`` waterfall."""
    if ctx.get("jev", None, strict=False) is None:
        raise RuntimeError("jev-safety-gate: the jevo service is not mounted")
    gate = JevSafetyGate(ctx, threshold=confidence_threshold)

    async def _pre_execute(
        exec_view: dict[str, Any], next_fn: Callable[..., Any]
    ) -> Any:
        return await gate.pre_execute(exec_view, next_fn)

    ctx.on("tools/pre-execute", _pre_execute, mode=EventMode.WATERFALL)


apply.inject = ["jev", "tools"]  # type: ignore[attr-defined]

__all__ = ["apply"]
