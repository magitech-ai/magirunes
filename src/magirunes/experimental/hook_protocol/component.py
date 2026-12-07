"""Animas component entry point for ``ctx.hookProtocol``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from animas import Context

from .service import HookProtocolService
from .service import apply as apply_service


def apply(
    ctx: Context, config: dict[str, Any] | None = None, **kwargs: Any
) -> Callable[[], None] | None:
    """Mount ``ctx.hookProtocol`` and load declarative hooks."""
    apply_service(ctx, config=config, **kwargs)
    return None


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["HookProtocolService", "apply"]
