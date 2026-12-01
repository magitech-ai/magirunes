"""Animas component entry point for the shared Jev decision service."""

from __future__ import annotations

import os
from typing import Any

from animas import Context

from mth_components.jev_service.service import (
    API_KEY_ENV,
    DEFAULT_ENDPOINT,
    DEFAULT_MODEL,
    JevService,
)


def apply(
    ctx: Context,
    *,
    api_key: str | None = None,
    model: str = DEFAULT_MODEL,
    endpoint: str = DEFAULT_ENDPOINT,
    **kwargs: Any,
) -> None:
    """Mount ``ctx.jev`` with the configured key, model and endpoint."""
    config: dict[str, Any] = {
        "api_key": api_key or os.environ.get(API_KEY_ENV, ""),
        "model": model,
        "endpoint": endpoint,
    }
    ctx.use(JevService, config)


__all__ = ["apply"]
