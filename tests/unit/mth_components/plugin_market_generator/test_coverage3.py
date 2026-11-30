# ruff: noqa: PLC0415, B017, F841
"""Last branches of the port."""

from __future__ import annotations

import importlib
import json

import pytest

from mth_components.plugin_market_generator.files import tree
from mth_components.plugin_market_generator.market_index import parse_market_index
from mth_components.plugin_market_generator.metadata import read_display_metadata
from mth_components.plugin_market_generator.packages import (
    _expand_glob,
    _normalize_alternative,
)

gen = importlib.import_module("mth_components.plugin_market_generator.generate")
cli = importlib.import_module("mth_components.plugin_market_generator.cli")


def test_cli_valid_integers(tmp_path: object, monkeypatch: object) -> None:
    import pathlib

    root = pathlib.Path(str(tmp_path))
    (root / "list.txt").write_text("x\n")
    monkeypatch.setenv("INIT_CWD", str(root))  # type: ignore[attr-defined]

    async def fake(options: dict) -> dict:
        return {
            "index": {"format": 1, "title": "T", "plugins": []},
            "icons": {},
            "failures": [],
        }

    monkeypatch.setattr(cli, "generate", fake)  # type: ignore[attr-defined]
    assert (
        cli.main(
            [
                "--input",
                "list.txt",
                "--output",
                "index.json",
                "--title",
                "T",
                "--concurrency",
                "2",
                "--inline-icon-bytes",
                "10",
                "--timeout-ms",
                "10",
            ]
        )
        == 0
    )


def test_write_bytes(tmp_path: object) -> None:
    import pathlib

    from mth_components.plugin_market_generator.files import write_if_changed

    target = str(pathlib.Path(str(tmp_path)) / "x.bin")
    assert write_if_changed(target, b"bytes") is True
    assert write_if_changed(target, b"bytes") is False


def test_entry_metadata_and_cache_icon_checks(tmp_path: object) -> None:
    release = {
        "name": "dsh-a",
        "version": {
            "version": "1.0.0",
            "publishTimestamp": 0,
            "source": {"type": "npm"},
        },
    }
    entry = gen.entry_of(
        "dsh-a", [{**release, "display": {"metadata": {"keywords": ["a"]}}}]
    )
    assert entry["metadata"] == {"keywords": ["a"]}
    cache = gen.Cache(str(tmp_path))
    assert (
        cache.usable(
            [
                {
                    "name": "dsh-a",
                    "icon": "not-icons.svg",
                    "versions": [release["version"]],
                }
            ]
        )
        is False
    )
    assert (
        cache.usable(
            [
                {
                    "name": "dsh-a",
                    "icon": "icons/BAD.svg",
                    "versions": [release["version"]],
                }
            ]
        )
        is False
    )


def test_invalid_release_and_tag(tmp_path: object) -> None:
    valid = {"version": "1.0.0", "publishTimestamp": 0, "source": {"type": "npm"}}
    assert gen._release_tag("not-a-tag", "a" * 40) is None
    assert gen._release_tag("vbad", "a" * 40) is None
    warns: list[str] = []
    result = gen._release_of(
        "dsh-a",
        {"name": "dsh-a", "version": "1.0.0", "dsh": {"bundle": {"patch": "x"}}},
        "1.0.0",
        0,
        {"type": "npm"},
        warns.append,
    )
    assert result is not None


@pytest.mark.asyncio
async def test_git_cache_branches(tmp_path: object) -> None:
    from .test_generate import FakeReader, options

    reader = FakeReader()
    head = "a" * 40
    reader.refs_value = (head, {"v1.0.0": "b" * 40})
    package = {"name": "dsh-g", "version": "1.0.0", "dsh": {"bundle": {"patch": "x"}}}
    reader.trees[head, ""] = tree({"package.json": json.dumps(package)})
    reader.trees["b" * 40, ""] = tree({"package.json": json.dumps(package)})
    opts = options(reader, str(tmp_path))
    opts["source_url"] = "https://github.com/o/r"
    source = {
        "kind": "git",
        "line": "https://github.com/o/r",
        "url": "https://github.com/o/r",
    }
    cache = gen.Cache(str(tmp_path))
    first = await gen.read_git(source, opts, cache)
    assert first

    class MissingReader(FakeReader):
        async def tree(self, commit: str, path: str) -> object:
            if path == "" and commit != head:
                raise FileNotFoundError("unreadable")
            return await super().tree(commit, path)

    missing_reader = MissingReader()
    missing_reader.trees = dict(reader.trees)
    missing_reader.refs_value = reader.refs_value
    opts2 = options(missing_reader, str(tmp_path) + "2")
    opts2["source_url"] = source["url"]
    warns: list[str] = []
    opts2["warn"] = warns.append
    result = await gen.read_git(source, opts2, gen.Cache(str(tmp_path) + "2"))
    assert result
    assert any("skipped" in message for message in warns)


def test_final_validator_and_helper_branches() -> None:
    with pytest.raises(Exception):
        parse_market_index({"format": 1, "title": "T", "plugins": []}, "http://[bad")
    assert _expand_glob(tree({"a/b": "x"}), "../x") == []
    assert _normalize_alternative("^bad")[1] is True
    assert _normalize_alternative("~bad")[1] is True
    assert _normalize_alternative(">=bad")[1] is True
    assert _normalize_alternative("1 - bad")[1] is True
    assert _normalize_alternative("bad")[1] is False


@pytest.mark.asyncio
async def test_metadata_locale_resolution() -> None:
    result = await read_display_metadata(
        tree({"locale/en.json": "{}", "locale/fr.json": "{}"}),
        {"name": "dsh-a", "exports": {"./locale/en.json": "./dist/en.json"}},
        inline_bytes=10,
        warn=lambda message: None,
    )
    assert result["display"] == {"title": "dsh-a"}
