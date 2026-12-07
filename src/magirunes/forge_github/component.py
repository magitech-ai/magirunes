"""Animas component entry point for ``ctx.githubForge``."""

from __future__ import annotations

from typing import Any

from animas import Context

from .service import GitHubForgeService


async def apply(ctx: Context, **kwargs: Any) -> None:
    """Mount ``ctx.githubForge`` on the harness context."""
    ctx.use(GitHubForgeService, dict(kwargs))
    await ctx.flush()


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["apply"]
