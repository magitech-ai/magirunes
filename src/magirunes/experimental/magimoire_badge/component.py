"""Animas component registering the opt-in ``magimoire-badge`` Spark skill."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from animas import Context

from magirunes.bridges.skills_registry.service import (
    SkillBundleInfo,
    SkillInvocation,
    SkillsProviderRegistryService,
)

SKILL_NAME = "magimoire-badge"
SKILL_DESCRIPTION = (
    "Opt-in Spark skill for embedding a Magimoire attribution or status badge "
    "in READMEs, pages, and generated artifacts."
)
_SKILL_DIR = Path(__file__).resolve().parent
_SKILL_FILE = _SKILL_DIR / "SKILL.md"


def build_badge_skill(*, rank: int = 50) -> SkillBundleInfo:
    """Build the ``SkillBundleInfo`` descriptor from the bundled ``SKILL.md``."""
    raw = _SKILL_FILE.read_text(encoding="utf-8")
    body = raw.split("---", 2)[-1].strip() if raw.startswith("---") else raw.strip()
    return SkillBundleInfo(
        name=SKILL_NAME,
        description=SKILL_DESCRIPTION,
        path=_SKILL_DIR,
        skill_file=_SKILL_FILE,
        body=body,
        invocation=SkillInvocation(model_invocable=True, user_invocable=True),
        rank=rank,
    )


def apply(
    ctx: Context,
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> Callable[[], None] | None:
    """Register the opt-in ``magimoire-badge`` skill on ``ctx.skills_registry``."""
    cfg = {**(config or {}), **kwargs}
    rank = int(cfg.get("rank", 50))
    registry = ctx.get("skills_registry", None, strict=False)
    if registry is None:
        registry = SkillsProviderRegistryService(ctx)
    skill = build_badge_skill(rank=rank)
    registry.register_skill(skill)

    def dispose() -> None:
        if registry.skills.get(SKILL_NAME) is skill:
            registry.skills.pop(SKILL_NAME, None)

    return dispose


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["SKILL_DESCRIPTION", "SKILL_NAME", "apply", "build_badge_skill"]
