"""Plugin market index generator (PARITY row 131).

Faithful Python port of the pinned dsh ``apps/plugin-market-generator`` tool.
npm and Git access are injected as a ``SourceReader`` so behavior is probeable
offline against pinned fixtures.
"""

from __future__ import annotations

from mth_components.plugin_market_generator.cli import build_parser, main, run
from mth_components.plugin_market_generator.generate import (
    Cache,
    SourceReader,
    generate,
)
from mth_components.plugin_market_generator.market_index import (
    MarketIndexError,
    parse_market_index,
)
from mth_components.plugin_market_generator.sources import parse_sources

__all__ = [
    "Cache",
    "MarketIndexError",
    "SourceReader",
    "build_parser",
    "generate",
    "main",
    "parse_market_index",
    "parse_sources",
    "run",
]
