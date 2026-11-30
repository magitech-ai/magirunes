# ruff: noqa: PLC0415, PTH, RUF012, SIM115
"""Coverage for the review-driven fidelity fixes."""

from __future__ import annotations

import asyncio
import importlib
import json

import pytest

from mth_components.plugin_market_generator.files import tree
from mth_components.plugin_market_generator.market_index import (
    MarketIndexError,
    parse_market_index,
)
from mth_components.plugin_market_generator.metadata import read_display_metadata
from mth_components.plugin_market_generator.metrics import metric_reader
from mth_components.plugin_market_generator.packages import dsh_range

gen = importlib.import_module("mth_components.plugin_market_generator.generate")


def version(source: dict | None = None, **overrides: object) -> dict:
    return {
        "version": "1.0.0",
        "publishTimestamp": 0,
        "source": source or {"type": "npm"},
        **overrides,
    }


def test_index_metadata_and_engines() -> None:
    parsed = parse_market_index(
        {
            "format": 1,
            "title": "T",
            "metadata": {
                "categories": {"cat": {"title": {"en": "Category"}}},
                "labels": {"lab": {"title": "Label"}},
                "sortKeys": {"sk": {"title": "Sort", "order": "asc"}},
            },
            "plugins": [
                {
                    "name": "dsh-a",
                    "versions": [version(engines={"dsh": ">=0.2.0"})],
                }
            ],
        },
        "https://index.invalid/index.json",
    )
    assert parsed["metadata"]["categories"]["cat"]["title"] == {"en": "Category"}
    assert parsed["metadata"]["sortKeys"]["sk"]["order"] == "asc"
    assert parsed["plugins"][0]["versions"][0]["engines"] == {"dsh": ">=0.2.0"}
    for bad in (
        {"engines": {"dsh": "workspace:*"}},
        {"engines": {"dsh": "not a range"}},
    ):
        with pytest.raises(MarketIndexError):
            parse_market_index(
                {
                    "format": 1,
                    "title": "T",
                    "plugins": [{"name": "dsh-a", "versions": [version(**bad)]}],
                },
                "https://index.invalid/index.json",
            )
    with pytest.raises(MarketIndexError):
        parse_market_index(
            {
                "format": 1,
                "title": "T",
                "metadata": {"categories": {"": {"title": "x"}}},
                "plugins": [],
            },
            "https://index.invalid/index.json",
        )
    with pytest.raises(MarketIndexError):
        parse_market_index(
            {
                "format": 1,
                "title": "T",
                "metadata": {"sortKeys": {"sk": {"title": "x"}}},
                "plugins": [],
            },
            "https://index.invalid/index.json",
        )
    with pytest.raises(MarketIndexError):
        parse_market_index(
            {
                "format": 1,
                "title": "T",
                "plugins": [
                    {
                        "name": "dsh-a",
                        "versions": [
                            version(
                                source={
                                    "type": "git",
                                    "url": "https://github.com/o/r/",
                                    "commit": "a" * 40,
                                }
                            )
                        ],
                    }
                ],
            },
            "https://index.invalid/index.json",
        )


@pytest.mark.asyncio
async def test_exports_arrays_and_repo_shorthands() -> None:
    manifest = {
        "name": "dsh-a",
        "exports": {"./icon": [{"require": "./missing.svg"}, {"import": "./i.svg"}]},
        "repository": "gitlab:jane/dsh-a",
    }
    result = await read_display_metadata(
        tree({"i.svg": "<svg/>"}),
        manifest,
        inline_bytes=10,
        warn=lambda message: None,
    )
    assert result["display"]["repository"] == {"url": "https://gitlab.com/jane/dsh-a"}
    assert "icon" in result["display"]
    result = await read_display_metadata(
        tree({}),
        {"name": "dsh-a", "exports": {"./icon": {}}},
        inline_bytes=10,
        warn=lambda message: None,
    )
    assert "icon" not in result["display"]


@pytest.mark.asyncio
async def test_metric_memoization() -> None:
    calls: list[str] = []

    async def http(url: str, headers: dict | None) -> object:
        calls.append(url)

        class Response:
            status_code = 200
            payload = {"downloads": 3}  # noqa: RUF012

        return Response()

    reader = metric_reader(
        "https://registry.npmjs.org/", lambda message: None, http_get=http
    )
    entry = {"name": "dsh-a", "versions": [{"source": {"type": "npm"}}], "metadata": {}}
    await reader(entry)
    await reader(dict(entry))
    assert len(calls) == 1


def test_dsh_range_x_and_zero() -> None:
    assert dsh_range({"peerDependencies": {"@deepseek-ai/dsh": ">=0.0.0"}}) == ">=0.0.0"
    assert dsh_range({"peerDependencies": {"@deepseek-ai/dsh": "1.x"}}) == "1.x"
    assert dsh_range({"peerDependencies": {"@deepseek-ai/dsh": "^1.x"}}) == "^1.x"
    assert (
        dsh_range(
            {
                "peerDependencies": {
                    "@deepseek-ai/dsh": "1.x",
                    "@deepseek-ai/dsh-x": ">=1.2.0",
                }
            }
        )
        == ">=1.0.0-0 <2.0.0-0 >=1.2.0"
    )


def test_release_invalid_entry_and_duplicate_files(tmp_path: object) -> None:
    warns: list[str] = []
    result = gen._release_of(
        "dsh-a",
        {"name": "dsh-a", "version": "1.0.0", "dsh": {"bundle": {"patch": "x"}}},
        "1.0.0",
        0,
        {"type": "git", "url": "https://github.com/o/r", "commit": "BAD"},
        warns.append,
    )
    assert result is None
    assert warns


@pytest.mark.asyncio
async def test_cache_data_icon_and_duplicate_unit(tmp_path: object) -> None:
    from .test_generate import FakeReader, options

    valid = {"version": "1.0.0", "publishTimestamp": 0, "source": {"type": "npm"}}
    cache = gen.Cache(str(tmp_path))
    assert (
        cache.usable(
            [
                {
                    "name": "dsh-a",
                    "icon": "data:image/png;base64,AA==",
                    "versions": [valid],
                }
            ]
        )
        is True
    )

    reader = FakeReader()
    head = "a" * 40
    reader.refs_value = (head, {"v1.0.0": "b" * 40, "dsh-g@1.0.0": "b" * 40})
    package = {"name": "dsh-g", "version": "1.0.0", "dsh": {"bundle": {"patch": "x"}}}
    reader.trees[head, ""] = tree({"package.json": json.dumps(package)})
    reader.trees["b" * 40, ""] = tree({"package.json": json.dumps(package)})
    opts = options(reader, str(tmp_path))
    opts["source_url"] = "https://github.com/o/r"
    result = await gen.read_git(
        {
            "kind": "git",
            "line": "https://github.com/o/r",
            "url": "https://github.com/o/r",
        },
        opts,
        gen.Cache(str(tmp_path)),
    )
    assert result


@pytest.mark.asyncio
async def test_exports_nested_conditions() -> None:
    result = await read_display_metadata(
        tree({"i.svg": "<svg/>"}),
        {
            "name": "dsh-a",
            "exports": {"./icon": {"browser": "./missing.svg", "import": "./i.svg"}},
        },
        inline_bytes=10,
        warn=lambda message: None,
    )
    assert "icon" in result["display"]


def test_last_branches(tmp_path: object) -> None:
    cache = gen.Cache(str(tmp_path))
    cache.write(cache.file("absent"), {"release": None}, [])
    assert cache.release(cache.file("absent")) is None
    assert asyncio.run(
        read_display_metadata(
            tree({}),
            {"name": "dsh-a", "exports": {"./icon": [{"require": "./missing.svg"}]}},
            inline_bytes=10,
            warn=lambda message: None,
        )
    )["display"] == {"title": "dsh-a"}
    assert asyncio.run(
        read_display_metadata(
            tree({}),
            {"name": "dsh-a", "exports": {"./icon": {"browser": "./x.svg"}}},
            inline_bytes=10,
            warn=lambda message: None,
        )
    )["display"] == {"title": "dsh-a"}
    from mth_components.plugin_market_generator.packages import (
        _expand_glob,
        _normalize_alternative,
    )

    assert _normalize_alternative("*") == ([], True)
    assert _expand_glob(tree({}), "../x") == []


@pytest.mark.asyncio
async def test_cached_git_absence_is_not_refetched(tmp_path: object) -> None:
    from .test_generate import FakeReader, options

    reader = FakeReader()
    head = "a" * 40
    tag = "b" * 40
    reader.refs_value = (head, {"v1.0.0": tag})
    package = {"name": "dsh-g", "version": "1.0.0", "dsh": {"bundle": {"patch": "x"}}}
    reader.trees[head, ""] = tree({"package.json": json.dumps(package)})
    reader.trees[tag, ""] = tree({"package.json": json.dumps(package)})
    directory = str(tmp_path)
    cache = gen.Cache(directory)
    cache.write(
        cache.file("release", 16384, "https://github.com/o/r", tag, ""),
        {"release": None},
        [],
    )
    opts = options(reader, directory)
    opts["source_url"] = "https://github.com/o/r"
    await gen.read_git(
        {
            "kind": "git",
            "line": "https://github.com/o/r",
            "url": "https://github.com/o/r",
        },
        opts,
        cache,
    )
    assert tag not in reader.fetched


@pytest.mark.asyncio
async def test_unusable_cached_release_is_refetched(tmp_path: object) -> None:
    from .test_generate import FakeReader, options

    reader = FakeReader()
    head = "a" * 40
    reader.refs_value = (head, {})
    package = {"name": "dsh-g", "version": "1.0.0", "dsh": {"bundle": {"patch": "x"}}}
    reader.trees[head, ""] = tree({"package.json": json.dumps(package)})
    directory = str(tmp_path)
    cache = gen.Cache(directory)
    cache.write(
        cache.file("release", 16384, "https://github.com/o/r", head, ""),
        {
            "release": {
                "name": "dsh-g",
                "version": {
                    "version": "bad",
                    "publishTimestamp": 0,
                    "source": {"type": "npm"},
                },
            }
        },
        [],
    )
    opts = options(reader, directory)
    opts["source_url"] = "https://github.com/o/r"
    result = await gen.read_git(
        {
            "kind": "git",
            "line": "https://github.com/o/r",
            "url": "https://github.com/o/r",
        },
        opts,
        cache,
    )
    assert result
    assert head in reader.fetched
