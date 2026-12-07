"""Animas component entry point for ``ctx.voice``."""

from __future__ import annotations

from typing import Any

from animas import Context

from .service import VoiceService


async def apply(ctx: Context, **kwargs: Any) -> None:
    """Mount ``ctx.voice`` on the harness context."""
    ctx.use(VoiceService, dict(kwargs))
    await ctx.flush()


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["apply"]
