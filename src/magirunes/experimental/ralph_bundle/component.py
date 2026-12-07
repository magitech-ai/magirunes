"""Animas component entry point for ``ctx.ralph`` and the ``ralph`` tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from animas import Context

from .service import RalphService
from .service import apply as apply_service


def apply(
    ctx: Context, config: Mapping[str, Any] | None = None, **kwargs: Any
) -> Callable[[], None] | None:
    """Mount ``ctx.ralph`` and register the optional ``ralph`` tool."""
    apply_service(ctx, config=config, **kwargs)
    return None


apply.inject = ["goals"]  # type: ignore[attr-defined]

__all__ = ["RalphService", "apply"]
