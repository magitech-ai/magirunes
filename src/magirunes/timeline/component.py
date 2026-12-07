"""Animas component entry point for ``ctx.timeline``."""

from __future__ import annotations

from typing import Any

from animas import Context

from .service import TimelineService


async def apply(ctx: Context, **kwargs: Any) -> None:
    """Mount ``ctx.timeline`` on the harness context."""
    ctx.use(TimelineService, dict(kwargs))
    await ctx.flush()


apply.inject = ["sessionProjections"]  # type: ignore[attr-defined]

__all__ = ["apply"]
