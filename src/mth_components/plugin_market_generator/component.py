"""Catalog entry for the plugin market generator tool.

The generator is a command-line tool; ``apply`` exists so the marketplace
catalog can discover it with the same manifest convention as other components.
"""

from __future__ import annotations

from typing import Any

from mth_components.plugin_market_generator.cli import main


def apply(*args: Any, **kwargs: Any) -> int:
    """Run the generator CLI, forwarding the supplied arguments."""
    return main(*args, **kwargs)
