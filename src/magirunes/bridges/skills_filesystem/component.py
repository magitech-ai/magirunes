"""Animas component entry point for skills filesystem provider."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from animas import Context

from magirunes.bridges.skills_filesystem.service import (
    SkillsFilesystemProviderService,
)
from magirunes.bridges.skills_registry.service import SkillsProviderRegistryService


async def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    skills_dir: str | Path | None = None,
    scope: str = "project",
    auto_discover: bool = True,
    **kwargs: Any,
) -> None:
    """Mount skills filesystem provider onto animas context.

    Registers SkillsFilesystemProviderService and discovers skills under
    skills_dir with the given scope. For multi-root discovery with scope
    precedence, callers mount the service directly and pass ``roots`` to
    ``discover_skills`` (as home-swe-home's context.py does).
    """
    cfg = {**(config or {}), **kwargs}
    eff_dir = skills_dir if skills_dir is not None else cfg.get("skills_dir")
    eff_scope = str(cfg.get("scope", scope))
    eff_auto = bool(cfg.get("auto_discover", auto_discover))
    if not ctx.has("skills_registry"):
        SkillsProviderRegistryService(ctx)
    if not ctx.has("skills_filesystem"):
        SkillsFilesystemProviderService(ctx)

    if eff_auto and ctx.has("skills_registry"):
        service: SkillsFilesystemProviderService = ctx.skills_filesystem
        root = Path(eff_dir) if eff_dir else Path(".agents/skills")
        service.discover_skills(roots=[(root, eff_scope)])
