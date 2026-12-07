"""Animas component entry point for OKF session catalog + loader tool."""

from __future__ import annotations

from typing import Any

from animas import Context

from magirunes.bridges.okf_loader.service import OKFSessionCatalogService
from magirunes.bridges.okf_registry.service import OKFProviderRegistryService


async def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    auto_activate: bool = True,
    **kwargs: Any,
) -> None:
    """Mount OKF session catalog + loader tool onto animas context.

    Registers OKFSessionCatalogService, injects catalog as
    <system-reminder> message, and provides okf_bundle({name}) tool.
    """
    cfg = {**(config or {}), **kwargs}
    eff_auto = bool(cfg.get("auto_activate", auto_activate))
    if not ctx.has("okf_registry"):
        OKFProviderRegistryService(ctx)
    if not ctx.has("okf_loader"):
        OKFSessionCatalogService(ctx)

    if eff_auto and ctx.has("okf_registry"):
        service: OKFSessionCatalogService = ctx.okf_loader
        service.activate()
