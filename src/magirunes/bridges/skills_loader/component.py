"""Animas component entry point for skills session catalog + loader tool."""

from __future__ import annotations

from typing import Any

from animas import Context

from magirunes.bridges.skills_loader.service import SkillsSessionCatalogService
from magirunes.bridges.skills_registry.service import SkillsProviderRegistryService


async def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    auto_activate: bool = True,
    **kwargs: Any,
) -> None:
    """Mount skills session catalog + loader tool onto animas context.

    Registers SkillsSessionCatalogService, injects catalog as
    <system-reminder> message, and provides skill({name}) tool.
    """
    cfg = {**(config or {}), **kwargs}
    eff_auto = bool(cfg.get("auto_activate", auto_activate))
    if not ctx.has("skills_registry"):
        SkillsProviderRegistryService(ctx)
    if not ctx.has("skills_loader"):
        SkillsSessionCatalogService(ctx)

    if eff_auto and ctx.has("skills_registry"):
        service: SkillsSessionCatalogService = ctx.skills_loader
        service.activate()
