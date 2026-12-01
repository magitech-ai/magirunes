"""Animas component entry point for Jev relevance-based compaction pruning."""

from __future__ import annotations

from typing import Any

from animas import Context

from mth_components.compaction.jev_compaction_relevance.relevance import (
    DEFAULT_CONFIDENCE_FLOOR,
    DEFAULT_MAX_CANDIDATES,
    DEFAULT_MIN_CHARS,
    DEFAULT_SCORE_THRESHOLD,
    RelevancePruner,
)


def apply(
    ctx: Context,
    *,
    min_chars: int = DEFAULT_MIN_CHARS,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    score_threshold: float = DEFAULT_SCORE_THRESHOLD,
    confidence_floor: float = DEFAULT_CONFIDENCE_FLOOR,
    **kwargs: Any,
) -> None:
    """Register the Jev relevance pruner with ``ctx.compaction``."""
    if ctx.get("jev", None, strict=False) is None:
        raise RuntimeError("jev-compaction-relevance: the jevo service is not mounted")
    compaction = ctx.get("compaction", None, strict=False)
    if compaction is None:
        raise RuntimeError(
            "jev-compaction-relevance: the compaction service is not mounted"
        )
    pruner = RelevancePruner(
        ctx,
        min_chars=min_chars,
        max_candidates=max_candidates,
        score_threshold=score_threshold,
        confidence_floor=confidence_floor,
    )
    compaction.register_pruner("jev-relevance", pruner.prune_session)


__all__ = ["apply"]
