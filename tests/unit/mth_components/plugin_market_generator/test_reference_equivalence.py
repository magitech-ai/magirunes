"""Machine-checked equivalence with outputs captured from the pinned TS reference.

The golden file was produced by executing ``dshRange`` from the pinned dsh tree
(``4b399c39a6d1479cd84ca591b4d7c88e24d38a96``) with ``tsx``. Every Python result
is compared against that captured output.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mth_components.plugin_market_generator.packages import dsh_range

FIXTURE = (
    Path(__file__).parents[3]
    / "fixtures"
    / "plugin_market_generator"
    / "dsh_range.golden.json"
)


@pytest.mark.parametrize(
    "case", json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
)
def test_dsh_range_matches_pinned_reference(case: dict) -> None:
    result = dsh_range(case["manifest"])
    actual = (
        {"error": str(result)} if isinstance(result, Exception) else {"value": result}
    )
    assert actual == case["expected"]
