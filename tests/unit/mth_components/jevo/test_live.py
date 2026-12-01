"""Live smoke test against the real TypeSafe Jev endpoint (opt-in).

Skips unless ``TYPESAFE_API_KEY`` is set. With a key it performs a real
round-trip through the shared ``ctx.jev`` service and asserts the response
contract, not a specific label (Jev's probabilities drift between releases).

Run explicitly::

    TYPESAFE_API_KEY=... uv run pytest \\
        tests/unit/mth_components/jevo/test_live.py \\
        -o addopts="" -q
"""

from __future__ import annotations

import os

import pytest
from animas import Context

from mth_components.jevo.component import apply

pytestmark = pytest.mark.skipif(
    not os.environ.get("TYPESAFE_API_KEY"),
    reason="TYPESAFE_API_KEY not set; live Jev smoke test skipped",
)


@pytest.mark.asyncio
async def test_live_choice_round_trip() -> None:
    ctx = Context()
    apply(ctx)
    await ctx.flush()
    answer = await ctx.jev.choice(
        {"tool": "read_file", "arguments": {"path": "README.md"}},
        "Is this a safe read-only workspace operation?",
        {"yes": "read only", "no": "anything else"},
    )
    assert answer.choice in {"yes", "no"}
    assert 0.0 <= answer.confidence <= 1.0
    assert abs(sum(answer.probabilities.values()) - 1.0) < 1e-6
