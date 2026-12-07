"""Animas component entry point for OKF filesystem provider."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from animas import Context

from magirunes.bridges.okf_filesystem.service import OKFFilesystemProviderService
from magirunes.bridges.okf_registry.service import OKFProviderRegistryService


async def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    knowledge_dir: str | Path | None = None,
    auto_discover: bool = True,
    **kwargs: Any,
) -> None:
    """Mount OKF filesystem provider onto animas context.

    Registers OKFFilesystemProviderService and discovers OKF bundles
    under knowledge_dir (default: agents-home/knowledge).
    """
    cfg = {**(config or {}), **kwargs}
    eff_dir = knowledge_dir if knowledge_dir is not None else cfg.get("knowledge_dir")
    eff_auto = bool(cfg.get("auto_discover", auto_discover))
    if not ctx.has("okf_registry"):
        OKFProviderRegistryService(ctx)
    if not ctx.has("okf_filesystem"):
        OKFFilesystemProviderService(ctx)

    if eff_auto and ctx.has("okf_registry"):
        service: OKFFilesystemProviderService = ctx.okf_filesystem
        root = Path(eff_dir) if eff_dir else Path("agents-home/knowledge")
        service.discover_bundles(roots=[(root, "project")])
