"""Animas component entry point for the opt-in Jev loop detector."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from animas import Context, EventMode

from mth_components.guards.jev_loop_detector.detector import (
    DEFAULT_MIN_CALLS,
    DEFAULT_THRESHOLD,
    DEFAULT_WINDOW,
    LoopDetector,
)


def apply(
    ctx: Context,
    *,
    threshold: float = DEFAULT_THRESHOLD,
    min_calls: int = DEFAULT_MIN_CALLS,
    window: int = DEFAULT_WINDOW,
    **kwargs: Any,
) -> None:
    """Mount the loop detector on the ``tools/post-execute`` waterfall."""
    if ctx.get("jev", None, strict=False) is None:
        raise RuntimeError("jev-loop-detector: the jevo service is not mounted")
    detector = LoopDetector(
        ctx, threshold=threshold, min_calls=min_calls, window=window
    )

    async def _post_execute(
        exec_view: Any, result: Any, next_fn: Callable[..., Any]
    ) -> Any:
        return await detector.post_execute(exec_view, result, next_fn)

    ctx.on("tools/post-execute", _post_execute, mode=EventMode.WATERFALL)


apply.inject = ["jev", "tools"]  # type: ignore[attr-defined]

__all__ = ["apply"]
