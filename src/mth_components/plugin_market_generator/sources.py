# ruff: noqa: E501
"""Parse the generator's source list.

Ports ``apps/plugin-market-generator/src/sources.ts``.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from mth_components.plugin_market_generator.market_index import (
    MarketIndexError,
    parse_market_index,
)


def _check(name: str, source: dict[str, Any]) -> None:
    parse_market_index(
        {
            "format": 1,
            "title": "check",
            "plugins": [
                {
                    "name": name,
                    "versions": [
                        {
                            "version": "0.0.0",
                            "publishTimestamp": 0,
                            "source": source,
                        }
                    ],
                }
            ],
        },
        "https://index.invalid/",
    )


def parse_sources(text: str) -> list[dict[str, str]]:
    """Parse one npm name or https Git URL per line, ignoring comments and repeats."""
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            if "://" in line:
                parsed = urlparse(line)
                if not parsed.scheme or not parsed.netloc:
                    raise MarketIndexError("$", "must be an absolute URL")
                url = parsed.geturl().rstrip("/")
                if url.endswith(".git"):
                    url = url[:-4]
                _check("placeholder", {"type": "git", "url": url, "commit": "0" * 40})
                source = {"kind": "git", "line": line, "url": url}
            else:
                _check(line, {"type": "npm"})
                source = {"kind": "npm", "line": line, "name": line}
        except MarketIndexError as error:
            raise ValueError(
                f"line {index + 1}: not an npm package name or an https Git repository URL "
                f"({error.reason}): {line}"
            ) from error
        key = f"{source['kind']}:{source.get('name', source.get('url'))}"
        if key in seen:
            continue
        seen.add(key)
        sources.append(source)
    return sources


__all__ = ["parse_sources"]
