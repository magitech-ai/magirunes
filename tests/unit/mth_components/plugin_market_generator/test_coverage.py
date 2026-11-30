# ruff: noqa: E731, PLC0415, PTH118
"""Additional probes covering validator and edge branches of the port."""

from __future__ import annotations

import asyncio
import base64
import json
import os

import pytest

from mth_components.plugin_market_generator import (
    cli,
    files,
    metrics,
)
from mth_components.plugin_market_generator.files import (
    PackageFiles,
    read_json_file,
    tree,
)
from mth_components.plugin_market_generator.market_index import (
    MarketIndexError,
    http_url,
    localized_text,
    package_path,
    parse_market_index,
    semver_key,
)
from mth_components.plugin_market_generator.metadata import (
    GENERATED_ICON,
    IconFile,
    extension_of,
    read_display_metadata,
)
from mth_components.plugin_market_generator.packages import (
    _expand_glob,
    _normalize_alternative,
    _satisfiable,
    _valid_range,
)


def index(plugin: dict | None = None, **overrides: object) -> dict:
    value: dict = {
        "format": 1,
        "title": "T",
        "plugins": [
            plugin
            or {
                "name": "dsh-a",
                "versions": [
                    {
                        "version": "1.0.0",
                        "publishTimestamp": 0,
                        "source": {"type": "npm"},
                    }
                ],
            }
        ],
    }
    value.update(overrides)
    return value


def version(source: dict | None = None, **overrides: object) -> dict:
    value: dict = {
        "version": "1.0.0",
        "publishTimestamp": 0,
        "source": source or {"type": "npm"},
    }
    value.update(overrides)
    return value


@pytest.mark.parametrize(
    "value",
    [
        index(plugin={"versions": [version()]}),
        index(plugin={"name": "", "versions": [version()]}),
        index(plugin={"name": "dsh-a", "title": 1, "versions": [version()]}),
        index(
            plugin={
                "name": "dsh-a",
                "title": {"EN": "x", "en": "y"},
                "versions": [version()],
            }
        ),
        index(plugin={"name": "dsh-a", "title": {"fr": "x"}, "versions": [version()]}),
        index(plugin={"name": "dsh-a", "author": 1, "versions": [version()]}),
        index(plugin={"name": "dsh-a", "homepage": 1, "versions": [version()]}),
        index(plugin={"name": "dsh-a", "repository": 1, "versions": [version()]}),
        index(plugin={"name": "dsh-a", "metadata": 1, "versions": [version()]}),
        index(
            plugin={
                "name": "dsh-a",
                "metadata": {"keywords": "x"},
                "versions": [version()],
            }
        ),
        index(
            plugin={
                "name": "dsh-a",
                "metadata": {"keywords": [1]},
                "versions": [version()],
            }
        ),
        index(
            plugin={
                "name": "dsh-a",
                "metadata": {"sortKeys": {"k": "x"}},
                "versions": [version()],
            }
        ),
        index(plugin={"name": "dsh-a", "versions": []}),
        index(
            plugin={"name": "dsh-a", "versions": [version(source={"type": "bogus"})]}
        ),
        index(
            plugin={
                "name": "dsh-a",
                "versions": [
                    version(
                        source={
                            "type": "git",
                            "url": "https://github.com/o/r",
                            "commit": "BAD",
                        }
                    )
                ],
            }
        ),
        index(
            plugin={
                "name": "dsh-a",
                "versions": [
                    version(
                        source={
                            "type": "git",
                            "url": "https://github.com/o/r",
                            "commit": "a" * 40,
                            "path": "../x",
                        }
                    )
                ],
            }
        ),
        index(plugin={"name": "dsh-a", "versions": [version(version="x")]}),
        index(plugin={"name": "dsh-a", "versions": [version(publishTimestamp=-1)]}),
        index(plugin={"name": "dsh-a", "versions": [version(), version()]}),
        index(
            plugin={"name": "dsh-a", "versions": [version()]},
            plugins=[
                {"name": "dsh-a", "versions": [version()]},
                {"name": "dsh-a", "versions": [version()]},
            ],
        ),
        index(description=1),
    ],
)
def test_rejects_invalid_index(value: dict) -> None:
    with pytest.raises(MarketIndexError):
        parse_market_index(value, "https://index.invalid/index.json")


@pytest.mark.parametrize(
    "value", ["ftp://x", "https://u:p@x", "https://x?y", "https://x#y", "x", ""]
)
def test_http_url_rejects(value: str) -> None:
    with pytest.raises(MarketIndexError):
        http_url(value, "$", ("https",))


@pytest.mark.parametrize("value", ["../a", ".", "a b", 1])
def test_package_path_rejects(value: object) -> None:
    with pytest.raises(MarketIndexError):
        package_path(value, "$")


def test_icon_validation() -> None:
    good = "data:image/png;base64," + base64.b64encode(b"x" * 10).decode()
    parsed = parse_market_index(
        index(
            plugin={
                "name": "dsh-a",
                "icon": good,
                "versions": [version()],
            }
        ),
        "https://index.invalid/index.json",
    )
    assert parsed["plugins"][0]["icon"] == good
    for icon in [
        "data:image/png;base64,!!!",
        "data:image/png;base64," + base64.b64encode(b"x" * (33 * 1024)).decode(),
        "javascript:x",
    ]:
        with pytest.raises(MarketIndexError):
            parse_market_index(
                index(plugin={"name": "dsh-a", "icon": icon, "versions": [version()]}),
                "https://index.invalid/index.json",
            )


def test_index_url_validation() -> None:
    with pytest.raises(MarketIndexError):
        parse_market_index(index(), "not a url")


def test_semver_key_and_helpers() -> None:
    assert semver_key("2.0.0") > semver_key("1.0.0")
    with pytest.raises(MarketIndexError):
        semver_key("bad")
    assert localized_text("x", "$") == "x"
    assert http_url("https://x", "$", ("https",)) == "https://x"
    assert package_path("a/b", "$") == "a/b"
    assert extension_of("x.SVG") == "svg"
    assert GENERATED_ICON.fullmatch("a" * 16 + ".svg") is not None


@pytest.mark.asyncio
async def test_metadata_exports_and_resources() -> None:
    manifest = {
        "name": "dsh-a",
        "exports": {
            "./icon": {"import": "./dist/i.svg"},
            "./locale/en.json": "./dist/locale/en.json",
        },
    }
    files = tree(
        {
            "dist/i.svg": "<svg/>",
            "dist/locale/en.json": json.dumps({"meta": {"title": "Alpha"}}),
        }
    )
    result = await read_display_metadata(
        files, manifest, inline_bytes=100, warn=lambda m: None
    )
    assert result["display"]["title"] == "Alpha"
    assert "icon" in result["display"]
    assert isinstance(IconFile("icons/a.svg", b"x").path, str)


def test_files_helpers(tmp_path: object) -> None:
    import pathlib

    path = pathlib.Path(str(tmp_path)) / "bad.json"
    path.write_text("{")
    assert read_json_file(str(path)) is None
    assert read_json_file(str(pathlib.Path(str(tmp_path)) / "missing")) is None
    big = PackageFiles({"big": files.FileEntry(1024 * 1024 + 1, lambda: b"x")})
    with pytest.raises(ValueError):
        asyncio.run(big.read("big"))


def test_package_helpers() -> None:
    assert _valid_range(">=1.0.0") is True
    assert _valid_range("") is False
    assert _valid_range("workspace:*") is False
    assert _satisfiable(["bad"]) is False
    assert _expand_glob(tree({"a/b": "x"}), "../x") == []
    assert _normalize_alternative("*") == ([], True)
    assert _normalize_alternative("~1.2.3")[0][1].endswith("-0")


@pytest.mark.asyncio
async def test_metrics_branches() -> None:
    class Response:
        def __init__(self, status: int, payload: object) -> None:
            self.status_code = status
            self.payload = payload

    async def http(url: str, headers: dict | None) -> Response:
        return Response(200, {"downloads": 5})

    async def bad(url: str, headers: dict | None) -> Response:
        return Response(500, {})

    async def invalid(url: str, headers: dict | None) -> Response:
        return Response(200, {"downloads": -1})

    entry = lambda: {
        "name": "dsh-a",
        "versions": [{"source": {"type": "npm"}}],
        "metadata": {},
    }
    warnings: list[str] = []
    reader = metrics.metric_reader(
        "https://registry.npmjs.org/", warnings.append, http_get=http
    )
    assert (await reader(entry()))["metadata"]["sortKeys"]["npm_weekly_downloads"] == 5
    reader = metrics.metric_reader(
        "https://registry.npmjs.org/", warnings.append, http_get=bad
    )
    assert await reader(entry()) == entry()
    reader = metrics.metric_reader(
        "https://registry.npmjs.org/", warnings.append, http_get=invalid
    )
    assert await reader(entry()) == entry()


@pytest.mark.asyncio
async def test_generate_edge_branches(tmp_path: object) -> None:
    import importlib

    generator = importlib.import_module(
        "mth_components.plugin_market_generator.generate"
    )

    from .test_generate import FakeReader, manifest, options

    reader = FakeReader()
    reader.packuments["dsh-a"] = {
        "versions": {"1.0.0": {**manifest("dsh-a", "1.0.0"), "private": True}},
        "time": {"1.0.0": "2026-01-01T00:00:00Z"},
    }
    warns: list[str] = []
    assert (
        await generator.read_npm(
            {"kind": "npm", "line": "dsh-a", "name": "dsh-a"},
            options(
                reader,
                str(tmp_path),
                warn=warns.append,
                recordRegistry=True,
                registry="https://x/",
            ),
            generator.Cache(str(tmp_path)),
        )
        == []
    )

    cache = generator.Cache(str(tmp_path))
    assert (
        cache.usable(
            [{"name": "dsh-a", "icon": "icons/not-generated.svg", "versions": []}]
        )
        is False
    )
    assert (
        cache.usable(
            [{"name": "dsh-a", "icon": "icons/" + "a" * 16 + ".svg", "versions": []}]
        )
        is False
    )
    assert cache.display(os.path.join(str(tmp_path), "missing")) is None

    assert generator.semver_valid("bad") is False
    assert generator._release_tag("not-a-tag", "a" * 40) is None
    assert generator._release_tag("v1.0.0", "a" * 40) is not None


def test_cli_failure_paths(
    tmp_path: object, monkeypatch: object, capsys: object
) -> None:
    import pathlib

    root = pathlib.Path(str(tmp_path))
    monkeypatch.setenv("INIT_CWD", str(root))  # type: ignore[attr-defined]
    assert cli.main(["--input", "missing", "--output", "x", "--title", "T"]) == 2
    assert "missing" in capsys.readouterr().err  # type: ignore[attr-defined]
    assert (
        cli.main(
            [
                "--input",
                "x",
                "--output",
                "y",
                "--title",
                "T",
                "--inline-icon-bytes",
                "0",
            ]
        )
        == 2
    )
