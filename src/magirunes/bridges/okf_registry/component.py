"""Animas component entry point for OKF provider registry."""

from __future__ import annotations

from typing import Any

from animas import Context

from magirunes.bridges.okf_registry.service import OKFProviderRegistryService


async def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount OKF provider registry onto animas context.

    Registers OKFProviderRegistryService as ``ctx.okf_registry``.
    The filesystem provider discovers bundles and registers them here.
    """
    del config, kwargs
    if not ctx.has("okf_registry"):
        OKFProviderRegistryService(ctx)
