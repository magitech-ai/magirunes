# ruff: noqa: E501, PLC0415, PTH107, PTH109, PTH112, PTH113, PTH117, PTH118, PTH120, PTH123, PTH208
"""Command-line entry for the plugin market index generator.

Ports ``apps/plugin-market-generator/src/cli.ts`` from the pinned reference.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Sequence
from typing import Any

from mth_components.plugin_market_generator.files import write_if_changed
from mth_components.plugin_market_generator.generate import generate
from mth_components.plugin_market_generator.metadata import GENERATED_ICON
from mth_components.plugin_market_generator.metrics import PUBLIC_NPM_REGISTRY
from mth_components.plugin_market_generator.sources import parse_sources

MAX_INLINE_ICON_BYTES = 32 * 1024


def _integer(maximum: int | None = None) -> Any:
    def parse(value: str) -> int:
        try:
            parsed = int(value)
        except ValueError:
            parsed = -1
        suffix = "" if maximum is None else f" up to {maximum}"
        if parsed < 1 or (maximum is not None and parsed > maximum):
            raise argparse.ArgumentTypeError(f"must be a positive integer{suffix}")
        return parsed

    return parse


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        unknown = re.fullmatch(r"unrecognized arguments: (--[\w-]+)", message)
        if unknown:
            message = f"unknown option '{unknown.group(1)}'"
        missing = re.fullmatch(r"the following arguments are required: (.*)", message)
        if missing:
            options = {"--input": "<file>", "--output": "<file>", "--title": "<text>"}
            first = missing.group(1).split(", ")[0]
            message = f"required option '{first} {options.get(first, '')}'.strip() not specified"
            message = message.replace(" '.strip()", "")
        super().error(message)


def build_parser() -> argparse.ArgumentParser:
    """Build the generator's argument parser."""
    parser = _Parser(
        prog="plugin-market-generator",
        description="Write a plugin market index from a list of npm packages and Git repositories.",
        epilog=(
            "Exit status: 0 when every source was read, 1 when some source fell back to its cached result or was omitted,\n"
            "2 for invalid arguments or input."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--input",
        required=True,
        metavar="<file>",
        help="source list: one npm package name or https Git URL per line; lines starting with # are comments",
    )
    parser.add_argument(
        "--output",
        required=True,
        metavar="<file>",
        help="index file to write; large icons go to icons/ beside it, and stale generated icons there are removed",
    )
    parser.add_argument("--title", required=True, metavar="<text>", help="market title")
    parser.add_argument("--description", metavar="<text>", help="market description")
    parser.add_argument(
        "--cache",
        metavar="<dir>",
        help="cache directory (default: .plugin-market-cache beside the input list)",
    )
    parser.add_argument(
        "--registry", default=PUBLIC_NPM_REGISTRY, metavar="<url>", help="npm registry"
    )
    parser.add_argument(
        "--inline-icon-bytes",
        type=_integer(MAX_INLINE_ICON_BYTES),
        default=16384,
        metavar="<n>",
        help=f"largest icon embedded as a data URL, at most {MAX_INLINE_ICON_BYTES} (default: 16384)",
    )
    parser.add_argument(
        "--concurrency",
        type=_integer(),
        default=4,
        metavar="<n>",
        help="sources read at once (default: 4)",
    )
    parser.add_argument(
        "--timeout-ms",
        type=_integer(),
        default=60000,
        metavar="<n>",
        help="deadline for one request or git command (default: 60000)",
    )
    return parser


def run(options: dict[str, Any]) -> int:
    """Run one generation with resolved options."""
    base = os.environ.get("INIT_CWD") or os.getcwd()
    input_path = (
        os.path.join(base, options["input"])
        if not os.path.isabs(options["input"])
        else options["input"]
    )
    output_path = (
        os.path.join(base, options["output"])
        if not os.path.isabs(options["output"])
        else options["output"]
    )
    registry = options["registry"].rstrip("/") + "/"
    github_token = os.environ.get("GITHUB_TOKEN", "").strip() or None
    with open(input_path, encoding="utf-8") as handle:
        sources = parse_sources(handle.read())
    options = dict(options)
    options.update(
        {
            "sources": sources,
            "cacheDir": (
                os.path.join(os.path.dirname(input_path), ".plugin-market-cache")
                if options.get("cache") is None
                else (
                    options["cache"]
                    if os.path.isabs(options["cache"])
                    else os.path.join(base, options["cache"])
                )
            ),
            "registry": registry,
            "recordRegistry": registry != PUBLIC_NPM_REGISTRY,
            "githubToken": github_token,
            "inlineIconBytes": options["inline_icon_bytes"],
            "concurrency": options["concurrency"],
            "limits": {
                "timeoutMs": options["timeout_ms"],
                "maxTarballBytes": 64 * 1024 * 1024,
            },
            "warn": lambda message: print(f"warning: {message}", file=sys.stderr),
        }
    )
    result = asyncio_run(generate(options))
    for path, cached in result["icons"].items():
        with open(cached, "rb") as handle:
            write_if_changed(
                os.path.join(os.path.dirname(output_path), path), handle.read()
            )
    icon_dir = os.path.join(os.path.dirname(output_path), "icons")
    if os.path.isdir(icon_dir):
        for name in os.listdir(icon_dir):
            file = os.path.join(icon_dir, name)
            if (
                GENERATED_ICON.fullmatch(name)
                and f"icons/{name}" not in result["icons"]
                and os.path.isfile(file)
            ):
                os.remove(file)
    changed = write_if_changed(
        output_path, f"{json.dumps(result['index'], indent=2)}\n"
    )
    plugins = len(result["index"]["plugins"])
    print(
        f"{'wrote' if changed else 'unchanged'} {output_path}: {plugins} plugin(s), {len(result['failures'])} failed source(s)"
    )
    return 0 if not result["failures"] else 1


def asyncio_run(coroutine: Any) -> Any:
    """Run one coroutine from the synchronous CLI."""
    import asyncio

    return asyncio.run(coroutine)


def main(argv: Sequence[str]) -> int:
    """Run the generator and return its process status."""
    parser = build_parser()
    try:
        values = vars(parser.parse_args(list(argv)))
    except SystemExit as error:
        return 0 if error.code == 0 else 2
    try:
        return run(values)
    except Exception as error:
        print(str(error), file=sys.stderr)
        return 2


__all__ = ["MAX_INLINE_ICON_BYTES", "build_parser", "main", "run"]
