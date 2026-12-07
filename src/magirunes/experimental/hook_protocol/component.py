"""Animas component entry point for ``ctx.hookProtocol``."""

from __future__ import annotations

from typing import Any

from animas import Context

from .service import apply as apply_service


async def apply(ctx: Context, **kwargs: Any) -> None:
    """Mount ``ctx.hookProtocol`` and load hooks from config/hooks.json."""
    await apply_service(ctx, **kwargs)
    await ctx.flush()


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["apply"]
