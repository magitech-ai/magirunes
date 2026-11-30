# ruff: noqa: PLC0415
"""Final edge coverage."""

from __future__ import annotations

import importlib
import json

import pytest

from mth_components.plugin_market_generator.files import tree
from mth_components.plugin_market_generator.metadata import read_display_metadata
from mth_components.plugin_market_generator.packages import (
    _expand_glob,
    _normalize_alternative,
)

gen = importlib.import_module("mth_components.plugin_market_generator.generate")


def test_generated_icon_missing_file(tmp_path: object) -> None:
    cache = gen.Cache(str(tmp_path))
    valid = {"version": "1.0.0", "publishTimestamp": 0, "source": {"type": "npm"}}
    assert (
        cache.usable(
            [
                {
                    "name": "dsh-a",
                    "icon": "icons/" + "c" * 16 + ".svg",
                    "versions": [valid],
                }
            ]
        )
        is False
    )


def test_release_tag_no_match() -> None:
    assert gen._release_tag("@", "a" * 40) is None


@pytest.mark.asyncio
async def test_git_non_bundle_and_display_cache(tmp_path: object) -> None:
    from .test_generate import FakeReader, options

    reader = FakeReader()
    head = "a" * 40
    reader.refs_value = (head, {"v1.0.0": "b" * 40})
    bundle = {"name": "dsh-g", "version": "1.0.0", "dsh": {"bundle": {"patch": "x"}}}
    reader.trees[head, ""] = tree({"package.json": json.dumps(bundle)})
    reader.trees["b" * 40, ""] = tree(
        {"package.json": json.dumps({"name": "dsh-g", "version": "1.0.0"})}
    )
    opts = options(reader, str(tmp_path))
    opts["source_url"] = "https://github.com/o/r"
    source = {
        "kind": "git",
        "line": "https://github.com/o/r",
        "url": "https://github.com/o/r",
    }
    directory = str(tmp_path)
    first = await gen.read_git(source, opts, gen.Cache(directory))
    assert first
    reader.refs_value = (head, {"v2.0.0": "b" * 40})
    second = await gen.read_git(source, opts, gen.Cache(directory))
    assert second


@pytest.mark.asyncio
async def test_metadata_locale_and_repository_edges() -> None:
    warnings: list[str] = []
    result = await read_display_metadata(
        tree(
            {
                "locale/en.json": "{}",
                "locale/fr.json": "{}",
                "other/fr.json": "{}",
            }
        ),
        {
            "name": "dsh-a",
            "exports": {
                "./locale/en.json": "./locale/en.json",
                "./locale/fr.json": "./other/fr.json",
            },
            "repository": "http://[bad",
        },
        inline_bytes=10,
        warn=warnings.append,
    )
    assert "title" in result["display"]
    assert any("names no http(s) repository page" in w for w in warnings)


def test_range_and_glob_edges() -> None:
    assert _normalize_alternative("1.2.x") == ([">=1.2.0-0", "<1.3.0-0"], False)
    assert _normalize_alternative("<=1.0.0")[0] == ["<1.0.1-0"]
    assert _expand_glob(tree({"a/b": "x"}), "../x") == []


def test_component_apply(monkeypatch: object) -> None:
    import importlib

    component = importlib.import_module(
        "mth_components.plugin_market_generator.component"
    )
    monkeypatch.setattr(component, "main", lambda *a, **k: 7)  # type: ignore[attr-defined]
    assert component.apply(["--help"]) == 7  # type: ignore[arg-type]
