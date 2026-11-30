# ruff: noqa: RUF043
"""Behavioral equivalence for source-list and index-format parsing."""

from __future__ import annotations

import pytest

from mth_components.plugin_market_generator.market_index import (
    MarketIndexError,
    parse_market_index,
)
from mth_components.plugin_market_generator.sources import parse_sources


def test_parse_sources_mirrors_reference() -> None:
    assert parse_sources(
        "# market\n\n@scope/dsh-a\ndsh-b\nhttps://github.com/o/r.git\n"
        "https://github.com/o/r/\ndsh-b\nhttps://gitlab.example.com/g/sub/r\n"
    ) == [
        {"kind": "npm", "line": "@scope/dsh-a", "name": "@scope/dsh-a"},
        {"kind": "npm", "line": "dsh-b", "name": "dsh-b"},
        {
            "kind": "git",
            "line": "https://github.com/o/r.git",
            "url": "https://github.com/o/r",
        },
        {
            "kind": "git",
            "line": "https://gitlab.example.com/g/sub/r",
            "url": "https://gitlab.example.com/g/sub/r",
        },
    ]


@pytest.mark.parametrize(
    "line,reason",
    [
        ("Not A Name", "must be a valid npm package name"),
        ("x" * 215, "must be a valid npm package name"),
        ("http://github.com/o/r", "must use https"),
        ("ssh://git@github.com/o/r", "must use https"),
        ("https://u:p@github.com/o/r", "must not contain credentials"),
        ("https://github.com/o/r#main", "must not contain a query or fragment"),
        ("https://github.com/o/r?ref=main", "must not contain a query or fragment"),
        (
            "https://github.com/r",
            "must name a repository with at least two path segments",
        ),
        (
            "https://example.com/o/r/archive.tar.gz",
            "must name a repository, not a tarball",
        ),
        ("https://", "must be an absolute URL"),
    ],
)
def test_parse_sources_rejects(line: str, reason: str) -> None:
    with pytest.raises(ValueError) as raised:
        parse_sources(line)
    assert f"({reason})" in str(raised.value)


def test_parse_sources_reports_line_number() -> None:
    with pytest.raises(ValueError, match="^line 2:"):
        parse_sources("\nhttps://u:p@github.com/o/r")


def test_index_validation_and_normalization() -> None:
    index = parse_market_index(
        {
            "format": 1,
            "title": "T",
            "plugins": [
                {
                    "name": "dsh-a",
                    "versions": [
                        {
                            "version": "1.0.0",
                            "publishTimestamp": 10,
                            "source": {"type": "npm"},
                        },
                        {
                            "version": "2.0.0-beta.1",
                            "publishTimestamp": 20,
                            "source": {
                                "type": "git",
                                "url": "https://github.com/o/r",
                                "commit": "a" * 40,
                            },
                        },
                    ],
                }
            ],
        },
        "https://index.invalid/index.json",
    )
    assert [v["version"] for v in index["plugins"][0]["versions"]] == [
        "2.0.0-beta.1",
        "1.0.0",
    ]


@pytest.mark.parametrize(
    "value,reason",
    [
        ({"format": 2, "title": "T", "plugins": []}, "$.format must be 1"),
        ({"format": 1, "title": "T", "plugins": {}}, "$.plugins must be an array"),
        (
            {"format": 1, "plugins": []},
            "$.title must be a string with a non-whitespace character",
        ),
        (
            {
                "format": 1,
                "title": "T",
                "plugins": [
                    {
                        "name": "Not A Name",
                        "versions": [
                            {
                                "version": "1.0.0",
                                "publishTimestamp": 0,
                                "source": {"type": "npm"},
                            }
                        ],
                    }
                ],
            },
            "must be a valid npm package name",
        ),
    ],
)
def test_index_errors(value: object, reason: str) -> None:
    with pytest.raises(MarketIndexError) as raised:
        parse_market_index(value, "https://index.invalid/index.json")
    assert reason in str(raised.value)
