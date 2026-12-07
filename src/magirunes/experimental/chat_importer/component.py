"""Animas component entry point for ``ctx.chatImporter``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from animas import Context

from .service import ChatImporterService
from .service import apply as apply_service


def apply(
    ctx: Context, config: Mapping[str, Any] | None = None, **kwargs: Any
) -> Callable[[], None] | None:
    """Mount ``ctx.chatImporter`` and register optional ``chat_import`` tool."""
    apply_service(ctx, config=config, **kwargs)
    return None


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["ChatImporterService", "apply"]
