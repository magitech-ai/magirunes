"""Animas component entry point for skills provider registry."""

from __future__ import annotations

from typing import Any

from animas import Context

from magirunes.bridges.skills_registry.service import SkillsProviderRegistryService


async def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount skills provider registry onto animas context.

    Registers SkillsProviderRegistryService as ``ctx.skills_registry``.
    The filesystem provider discovers skills and registers them here.
    """
    del config, kwargs
    if not ctx.has("skills_registry"):
        SkillsProviderRegistryService(ctx)
