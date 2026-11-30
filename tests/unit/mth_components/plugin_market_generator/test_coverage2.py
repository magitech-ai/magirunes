# ruff: noqa: PLC0415, PTH110, PTH118
"""Final probes for remaining validator and generator branches."""

from __future__ import annotations

import importlib
import json
import os

import pytest

from mth_components.plugin_market_generator.files import PackageFiles, tree
from mth_components.plugin_market_generator.market_index import (
    MarketIndexError,
    http_url,
    localized_text,
    parse_market_index,
)
from mth_components.plugin_market_generator.metadata import read_display_metadata
from mth_components.plugin_market_generator.packages import (
    _bump,
    _normalize_alternative,
)

gen = importlib.import_module("mth_components.plugin_market_generator.generate")


def test_validator_branches() -> None:
    assert localized_text({"en": "x"}, "$") == {"en": "x"}
    with pytest.raises(MarketIndexError):
        http_url("http://[bad", "$", ("https",))
    parsed = parse_market_index(
        {
            "format": 1,
            "title": "T",
            "plugins": [
                {
                    "name": "dsh-a",
                    "repository": {
                        "url": "https://github.com/o/r",
                        "directory": "packages/a",
                    },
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
        "https://index.invalid/index.json",
    )
    assert parsed["plugins"][0]["repository"]["directory"] == "packages/a"


def test_package_files_resolve_static() -> None:
    assert PackageFiles.resolve("a", "../b") == "b"


def test_semver_helper_branches() -> None:
    assert _bump((1, 2, 3, ""), "major") == "2.0.0-0"
    for range_text in ("1 - bad", "^bad", "~bad", ">=bad", "bad", "<=bad"):
        values, wildcard = _normalize_alternative(range_text)
        assert wildcard or values


@pytest.mark.asyncio
async def test_metadata_exotic_branches() -> None:
    result = await read_display_metadata(
        tree({"locale/en.json": "{}"}),
        {"name": "dsh-a", "exports": {"./locale/en.json": {"require": "./x.json"}}},
        inline_bytes=10,
        warn=lambda message: None,
    )
    assert "title" in result["display"]
    result = await read_display_metadata(
        tree({"locale/en.json": "{}", "locale/fr.json": "{}"}),
        {
            "name": "dsh-a",
            "exports": {
                "./locale/en.json": "./dist/en.json",
                "./locale/fr.json": "./other/fr.json",
            },
        },
        inline_bytes=10,
        warn=lambda message: None,
    )
    assert result["display"] == {"title": "dsh-a"}
    result = await read_display_metadata(
        tree({"README.md": "x"}),
        {"name": "dsh-a", "homepage": "http://[bad"},
        inline_bytes=10,
        warn=lambda message: None,
    )
    assert "homepage" not in result["display"]


@pytest.mark.asyncio
async def test_cache_and_release_branches(tmp_path: object) -> None:
    directory = str(tmp_path)
    cache = gen.Cache(directory)
    assert (
        cache.usable([{"name": "dsh-a", "icon": "icons/x.svg", "versions": []}])
        is False
    )
    assert (
        cache.usable(
            [{"name": "dsh-a", "icon": "icons/" + "a" * 16 + ".svg", "versions": []}]
        )
        is False
    )
    valid_version = {
        "version": "1.0.0",
        "publishTimestamp": 0,
        "source": {"type": "npm"},
    }
    assert (
        cache.usable(
            [
                {
                    "name": "dsh-a",
                    "icon": "data:image/png;base64,AA==",
                    "versions": [valid_version],
                }
            ]
        )
        is True
    )
    display = {"title": "dsh-a"}
    cache.write(cache.file("display"), {"display": display}, [])
    assert cache.display(cache.file("display")) == display
    release = {
        "name": "dsh-a",
        "version": {
            "version": "1.0.0",
            "publishTimestamp": 0,
            "source": {"type": "npm"},
        },
    }
    cache.write(cache.file("release"), {"release": release}, [])
    assert cache.release(cache.file("release")) == release
    cache.write(cache.file("empty"), {"release": None}, [])
    assert cache.release(cache.file("empty")) is None
    cache.write(
        cache.file("icon"),
        {"plugins": []},
        [
            __import__(
                "mth_components.plugin_market_generator.metadata", fromlist=["IconFile"]
            ).IconFile("icons/" + "b" * 16 + ".svg", b"x")
        ],
    )
    assert os.path.exists(os.path.join(directory, "icons", "b" * 16 + ".svg"))


@pytest.mark.asyncio
async def test_release_and_display_warnings(tmp_path: object) -> None:
    from .test_generate import FakeReader, manifest, options

    reader = FakeReader()
    reader.packuments["dsh-a"] = {
        "versions": {
            "1.0.0": {**manifest("dsh-a", "1.0.0"), "engines": {"dsh": "workspace:*"}},
            "2.0.0": {**manifest("dsh-a", "2.0.0"), "engines": {"dsh": ">=0.2.0"}},
        },
        "time": {"1.0.0": "2026-01-01T00:00:00Z", "2.0.0": "2026-02-01T00:00:00Z"},
    }
    big = "x" * 100
    reader.tarballs["dsh-a", "2.0.0"] = (
        tree({"package.json": json.dumps(manifest("dsh-a", "2.0.0")), "icon.svg": big}),
        manifest("dsh-a", "2.0.0", {"icon": "icon.svg"}),
    )
    warns: list[str] = []
    entries = await gen.read_npm(
        {"kind": "npm", "line": "dsh-a", "name": "dsh-a"},
        options(reader, str(tmp_path), warn=warns.append, inlineIconBytes=1),
        gen.Cache(str(tmp_path)),
    )
    assert entries[0]["versions"][0]["engines"] == {"dsh": ">=0.2.0"}
    assert any("skipped" in message for message in warns)


@pytest.mark.asyncio
async def test_git_branches(tmp_path: object) -> None:
    from .test_generate import FakeReader, options

    reader = FakeReader()
    head = "a" * 40
    reader.refs_value = (head, {"bad": "b" * 40})
    package = {"name": "dsh-g", "version": "1.0.0", "dsh": {"bundle": {"patch": "x"}}}
    reader.trees[head, ""] = tree({"package.json": json.dumps(package)})
    warns: list[str] = []
    opts = options(reader, str(tmp_path), warn=warns.append)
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
    assert [p["name"] for p in result] == ["dsh-g"]
    cached = await gen.read_git(
        {
            "kind": "git",
            "line": "https://github.com/o/r",
            "url": "https://github.com/o/r",
        },
        opts,
        gen.Cache(str(tmp_path)),
    )
    assert cached == result

    reader.trees[head, ""] = tree(
        {
            "dsh-p/package.json": json.dumps(
                {"name": "priv", "private": True, "dsh": {"bundle": {"patch": "x"}}}
            )
        }
    )
    warns.clear()
    await gen.read_git(
        {
            "kind": "git",
            "line": "https://github.com/o/r",
            "url": "https://github.com/o/r",
        },
        opts,
        gen.Cache(str(tmp_path) + "2"),
    )
    assert any("every package" in message for message in warns)

    reader.trees[head, ""] = tree(
        {"dsh-p/package.json": json.dumps({"dsh": {"bundle": {"patch": "x"}}})}
    )
    warns.clear()
    await gen.read_git(
        {
            "kind": "git",
            "line": "https://github.com/o/r",
            "url": "https://github.com/o/r",
        },
        opts,
        gen.Cache(str(tmp_path) + "3"),
    )
    assert any("has no name" in message for message in warns)

    reader.trees[head, ""] = tree({})
    warns.clear()
    await gen.read_git(
        {
            "kind": "git",
            "line": "https://github.com/o/r",
            "url": "https://github.com/o/r",
        },
        opts,
        gen.Cache(str(tmp_path) + "4"),
    )
    assert any("no package declares" in message for message in warns)


@pytest.mark.asyncio
async def test_generate_duplicates_and_icons(tmp_path: object) -> None:
    from .test_generate import FakeReader, manifest, options

    reader = FakeReader()
    for name in ("dsh-a", "dsh-b"):
        reader.packuments[name] = {
            "versions": {"1.0.0": manifest(name, "1.0.0")},
            "time": {"1.0.0": "2026-01-01T00:00:00Z"},
        }
        reader.tarballs[name, "1.0.0"] = (
            tree(
                {
                    "package.json": json.dumps(manifest(name, "1.0.0")),
                    "icon.svg": name * 4,
                }
            ),
            manifest(name, "1.0.0", {"icon": "icon.svg"}),
        )
    warns: list[str] = []
    result = await gen.generate(
        options(
            reader,
            str(tmp_path),
            inlineIconBytes=1,
            sources=[
                {"kind": "npm", "line": "dsh-a", "name": "dsh-a"},
                {"kind": "npm", "line": "dsh-a", "name": "dsh-a"},
                {"kind": "npm", "line": "dsh-b", "name": "dsh-b"},
            ],
            warn=warns.append,
        )
    )
    assert len(result["icons"]) == 2
    assert any("more than one source" in message for message in warns)


def test_cli_icon_writing(
    tmp_path: object, monkeypatch: object, capsys: object
) -> None:
    import pathlib

    cli = importlib.import_module("mth_components.plugin_market_generator.cli")
    root = pathlib.Path(str(tmp_path))
    (root / "list.txt").write_text("x\n")
    icon = root / "icons" / ("a" * 16 + ".svg")
    icon.parent.mkdir()
    icon.write_text("stale")
    monkeypatch.setenv("INIT_CWD", str(root))  # type: ignore[attr-defined]

    async def fake_generate(options: dict) -> dict:
        cached = root / "cached.svg"
        cached.write_text("icon")
        return {
            "index": {"format": 1, "title": "T", "plugins": []},
            "icons": {"icons/" + "b" * 16 + ".svg": str(cached)},
            "failures": [],
        }

    monkeypatch.setattr(cli, "generate", fake_generate)  # type: ignore[attr-defined]
    assert (
        cli.main(["--input", "list.txt", "--output", "index.json", "--title", "T"]) == 0
    )
    assert not icon.exists()
    assert (root / "icons" / ("b" * 16 + ".svg")).exists()
    assert (
        cli.main(["--input", "list.txt", "--output", "index.json", "--title", "T"]) == 0
    )
    assert "unchanged" in capsys.readouterr().out  # type: ignore[attr-defined]
    assert (
        cli.main(
            ["--input", "x", "--output", "y", "--title", "T", "--concurrency", "abc"]
        )
        == 2
    )
