"""Component mounting tests for jev-compaction-relevance."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from animas import Context
from magitech_harness.compaction.service import CompactionService

from mth_components.compaction.jev_compaction_relevance.component import apply


def test_apply_requires_jevo_service() -> None:
    ctx = Context()
    CompactionService(ctx)
    with pytest.raises(RuntimeError, match="jevo service is not mounted"):
        apply(ctx)


def test_apply_requires_compaction_service() -> None:
    ctx = Context()
    ctx._services["jev"] = AsyncMock()
    with pytest.raises(RuntimeError, match="compaction service is not mounted"):
        apply(ctx)


@pytest.mark.asyncio
async def test_apply_registers_named_pruner() -> None:
    ctx = Context()
    ctx._services["jev"] = AsyncMock()
    compaction = CompactionService(ctx)
    apply(ctx)
    assert compaction.list_pruners() == ["jev-relevance"]
