"""Animas component entry point for the opt-in Jev injection screen."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from animas import Context, EventMode

from mth_components.guards.jev_injection_screen.screen import (
    DEFAULT_THRESHOLD,
    InjectionScreen,
)


def apply(
    ctx: Context,
    *,
    threshold: float = DEFAULT_THRESHOLD,
    **kwargs: Any,
) -> None:
    """Mount the injection screen on the ``tools/post-execute`` waterfall."""
    if ctx.get("jev", None, strict=False) is None:
        raise RuntimeError("jev-injection-screen: the jevo service is not mounted")
    screen = InjectionScreen(ctx, threshold=threshold)

    async def _post_execute(
        exec_view: Any, result: Any, next_fn: Callable[..., Any]
    ) -> Any:
        return await screen.post_execute(exec_view, result, next_fn)

    ctx.on("tools/post-execute", _post_execute, mode=EventMode.WATERFALL)


apply.inject = ["jev", "tools"]  # type: ignore[attr-defined]

__all__ = ["apply"]
