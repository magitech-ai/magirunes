"""Animas component entry point for ``ctx.worktrees``."""

from __future__ import annotations

from typing import Any

from animas import Context

from .service import WorktreeService


async def apply(ctx: Context, **kwargs: Any) -> None:
    """Mount ``ctx.worktrees`` on the harness context."""
    ctx.use(WorktreeService, dict(kwargs))
    await ctx.flush()


apply.inject = ["workingDirectory"]  # type: ignore[attr-defined]

__all__ = ["apply"]
