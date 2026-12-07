"""Unit tests for opt-in ``experimental/magimoire_badge`` Spark skill."""

from __future__ import annotations

import pytest
from animas import Context

from magirunes.bridges.skills_registry.service import SkillsProviderRegistryService
from magirunes.experimental.magimoire_badge import (
    SKILL_DESCRIPTION,
    SKILL_NAME,
    apply,
    build_badge_skill,
)


@pytest.mark.asyncio
async def test_magimoire_badge_registers_and_disposes_cleanly() -> None:
    # Auto-mounts SkillsProviderRegistryService when absent
    ctx = Context()
    disposer = apply(ctx)
    assert disposer is not None
    skill = ctx.skills_registry.get_skill(SKILL_NAME)
    assert skill is not None
    assert skill.description == SKILL_DESCRIPTION
    assert "Powered by Magimoire" in skill.body
    assert skill.invocation.model_invocable is True
    assert skill.invocation.user_invocable is True

    disposer()
    assert ctx.skills_registry.get_skill(SKILL_NAME) is None
    # Idempotent second dispose
    disposer()
    await ctx.fiber.dispose()

    # Reuses existing SkillsProviderRegistryService and respects rank
    ctx2 = Context()
    reg = SkillsProviderRegistryService(ctx2)
    higher = build_badge_skill(rank=10)
    reg.register_skill(higher)
    disposer2 = apply(ctx2, config={"rank": 99})
    assert disposer2 is not None
    # Higher-priority rank-10 skill wins tie/conflict and stays registered on dispose
    assert reg.get_skill(SKILL_NAME) is higher
    disposer2()
    assert reg.get_skill(SKILL_NAME) is higher
    await ctx2.fiber.dispose()
