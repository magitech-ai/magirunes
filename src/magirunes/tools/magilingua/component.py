"""Animas component registering the Magilingua checking/execution tools."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from animas import Context
from magimoire.tools.schema import define_tool

from magirunes.tools.magilingua.check import MagilinguaChecker
from magirunes.tools.magilingua.run import MagilinguaRunner


def apply(
    ctx: Context,
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Register ``magilingua_check`` and ``magilingua_run`` tools."""
    del kwargs
    checker = MagilinguaChecker(ctx, config=config)
    ctx.tools.register(
        define_tool(
            name="magilingua_check",
            description=(
                "Check Magilingua source and return its structured diagnostics. "
                "Use this to validate agent-written `.magilingua` code before "
                "running it. This tool never executes the source; input is limited "
                "to 32 KiB and checking has a five-second deadline."
            ),
            parameters={
                "source": {
                    "type": "string",
                    "required": True,
                    "description": (
                        "Complete Magilingua source text (UTF-8, at most 32 KiB). "
                        'Example: `fn main() { print("hello") }`.'
                    ),
                }
            },
            execute=checker.check,
        )
    )
    runner = MagilinguaRunner(ctx, config=config)
    ctx.tools.register(
        define_tool(
            name="magilingua_run",
            description=(
                "Execute Magilingua source under a bounded, sandboxed policy and "
                "return its output and trap (if any). Effects are fixed by the "
                "tool: `io` and `fs` confined to a temporary workspace that is "
                "discarded afterwards; `time` and `rand` are denied. Input is "
                "limited to 32 KiB and execution has a five-second deadline."
            ),
            parameters={
                "source": {
                    "type": "string",
                    "required": True,
                    "description": (
                        "Complete Magilingua source text (UTF-8, at most 32 KiB). "
                        'Example: `fn main() { print("hello") }`.'
                    ),
                }
            },
            execute=runner.run,
        )
    )


apply.inject = ["tools", "subprocess", "sandbox"]  # type: ignore[attr-defined]
