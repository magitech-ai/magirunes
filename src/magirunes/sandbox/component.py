"""Animas component entry point for sandbox-ladder."""

from __future__ import annotations

from typing import Any

from animas import Context

from magirunes.sandbox.ladder import PrivilegeLevel, SandboxService


def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Animas component registering the SandboxService as ``ctx.sandboxLadder``.

    Accepts a config dict (passed positionally by Animas on fiber mount) merged
    with keyword arguments, so ``apply(ctx, {"max_level": "network"})`` and
    ``apply(ctx, max_level="network")`` behave identically.
    """
    cfg = {**(config or {}), **kwargs}
    level = PrivilegeLevel(str(cfg.get("max_level", "strict")).lower())
    enforce = bool(cfg.get("enforce", True))
    bwrap_path = cfg.get("bwrap_path")
    ctx.use(
        SandboxService,
        max_level=level,
        enforce=enforce,
        bwrap_path=bwrap_path,
    )
