# ruff: noqa: E501
"""Behavioral equivalence for display metadata extraction."""

from __future__ import annotations

import json

import pytest

from mth_components.plugin_market_generator.files import tree
from mth_components.plugin_market_generator.metadata import read_display_metadata


async def display(files: object, manifest: dict, inline: int = 100) -> dict:
    warnings: list[str] = []
    result = await read_display_metadata(
        files, manifest, inline_bytes=inline, warn=warnings.append
    )  # type: ignore[arg-type]
    return {**result, "warnings": warnings}


@pytest.mark.asyncio
async def test_keywords_and_absence() -> None:
    result = await display(
        tree({}),
        {"name": "dsh-a", "keywords": ["search", "", " search ", "search", "搜索"]},
    )
    assert result["display"] == {
        "title": "dsh-a",
        "metadata": {"keywords": ["search", "", " search ", "search", "搜索"]},
    }
    assert result["warnings"] == []
    assert (await display(tree({}), {"name": "dsh-a"}))["display"] == {"title": "dsh-a"}
    for keywords in [["search", 1], None, "search", 1, False, {}]:
        result = await display(tree({}), {"name": "dsh-a", "keywords": keywords})
        assert result["display"] == {"title": "dsh-a"}
        assert result["warnings"] == [
            "package.json keywords must be an array of strings; it is omitted"
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "repository,expected",
    [
        ("github:jane/dsh-a", {"url": "https://github.com/jane/dsh-a"}),
        ("jane/dsh-a", {"url": "https://github.com/jane/dsh-a"}),
        ("  github:jane/dsh-a  ", {"url": "https://github.com/jane/dsh-a"}),
        ("github:jane/dsh-a#semver:^1", {"url": "https://github.com/jane/dsh-a"}),
        (
            {
                "type": "git",
                "url": "git+ssh://git@github.com/jane/plugins.git",
                "directory": "packages/a",
            },
            {"url": "https://github.com/jane/plugins", "directory": "packages/a"},
        ),
        (
            {
                "url": "git+https://u:p@git.example/g/sub/r.git?x=1#main",
                "directory": "./packages/a/",
            },
            {"url": "https://git.example/g/sub/r", "directory": "packages/a"},
        ),
        ({"url": "http://git.intranet/o/r"}, {"url": "http://git.intranet/o/r"}),
    ],
)
def test_repository(repository: object, expected: dict[str, str]) -> None:
    result = __import__("asyncio").run(
        display(tree({}), {"name": "dsh-a", "repository": repository})
    )
    assert result["display"] == {"title": "dsh-a", "repository": expected}
    assert result["warnings"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "repository",
    [
        "git://git.example/o/r.git",
        {"url": "ssh://git@git.example/o/r.git"},
        {"directory": "packages/a"},
        3,
    ],
)
async def test_unlinkable_repository(repository: object) -> None:
    result = await display(tree({}), {"name": "dsh-a", "repository": repository})
    assert result["display"] == {"title": "dsh-a"}
    assert result["warnings"] == [
        f"package.json repository {json.dumps(repository)} names no http(s) repository page; it is omitted"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("directory", ["../a", "a/./b", "a b", 4])
async def test_bad_repository_directory(directory: object) -> None:
    result = await display(
        tree({}),
        {
            "name": "dsh-a",
            "repository": {"url": "https://github.com/o/r", "directory": directory},
        },
    )
    assert result["display"] == {
        "title": "dsh-a",
        "repository": {"url": "https://github.com/o/r"},
    }
    assert result["warnings"] == [
        f"package.json repository.directory {json.dumps(directory)} is not a relative directory; it is omitted"
    ]


@pytest.mark.asyncio
async def test_homepage() -> None:
    result = await display(
        tree({}), {"name": "dsh-a", "homepage": "https://github.com/jane/dsh-a#readme"}
    )
    assert result["display"] == {
        "title": "dsh-a",
        "homepage": "https://github.com/jane/dsh-a#readme",
    }
    result = await display(
        tree({}),
        {
            "name": "dsh-a",
            "homepage": "javascript:alert(1)",
            "repository": "https://github.com/jane/dsh-a",
        },
    )
    assert result["display"] == {
        "title": "dsh-a",
        "repository": {"url": "https://github.com/jane/dsh-a"},
    }
    assert result["warnings"] == [
        'package.json homepage "javascript:alert(1)" is not an http(s) URL; it is omitted'
    ]
    assert (await display(tree({}), {"name": "dsh-a", "homepage": "docs/readme"}))[
        "display"
    ] == {"title": "dsh-a"}


@pytest.mark.asyncio
async def test_locales_and_author() -> None:
    files = tree(
        {
            "locale/en.json": json.dumps({"meta": {"title": "Alpha"}}),
            "locale/fr.json": json.dumps({"meta": {}}),
            "locale/zh.json": json.dumps(
                {"meta": {"title": "甲", "description": "做甲"}}
            ),
            "locale/FR.json": json.dumps({"meta": {"title": "Alpha (fr)"}}),
            "locale/Bad_Name.json": "{}",
            "locale/de.json": "{",
            "locale/es.json": "[]",
            "locale/it.json": json.dumps({"meta": "x"}),
            "locale/ja.json": json.dumps({"meta": {"title": 1}}),
            "locale/readme.md": "not a locale",
        }
    )
    result = await display(
        files,
        {
            "name": "dsh-a",
            "description": "Does A",
            "author": {"name": "Jane", "email": "j@example.com"},
        },
    )
    assert result["display"] == {
        "title": {"en": "Alpha", "fr": "Alpha (fr)", "zh": "甲"},
        "description": {"en": "Does A", "zh": "做甲"},
        "author": "Jane",
    }
    assert any(
        "Bad_Name.json ignored: its name is not a language id" in w
        for w in result["warnings"]
    )
    assert any("de.json ignored:" in w for w in result["warnings"])
    assert any(
        "es.json ignored: must be a JSON object" in w for w in result["warnings"]
    )
    assert any("fr.json ignored: duplicates locale fr" in w for w in result["warnings"])
    assert any(
        "it.json ignored: meta must be an object" in w for w in result["warnings"]
    )
    assert any(
        "ja.json ignored: meta.title must be a non-empty string" in w
        for w in result["warnings"]
    )


@pytest.mark.asyncio
async def test_locale_fallbacks() -> None:
    result = await display(
        tree({"locale/zh.json": json.dumps({"meta": {"title": "甲"}})}),
        {"name": "dsh-a", "author": "Jane <j@example.com>"},
    )
    assert result["display"] == {"title": "dsh-a", "author": "Jane"}
    result = await display(
        tree({"locale/en.json": json.dumps({"meta": {"description": "English only"}})}),
        {"name": "dsh-a", "author": {"url": "x"}},
    )
    assert result["display"] == {"title": "dsh-a", "description": "English only"}
    result = await display(
        tree(
            {
                "locale/en.json": "{}",
                "locale/zh.json": json.dumps({"meta": {"description": "只有中文"}}),
            }
        ),
        {"name": "dsh-a"},
    )
    assert result["display"] == {"title": "dsh-a"}


@pytest.mark.asyncio
async def test_icon_inlining_and_files() -> None:
    svg = "<svg/>"
    result = await display(
        tree({"icon.svg": svg}), {"name": "dsh-a", "icon": "icon.svg"}, inline=100
    )
    assert (
        result["display"]["icon"]
        == "data:image/svg+xml;base64,"
        + __import__("base64").b64encode(svg.encode()).decode()
    )
    result = await display(
        tree({"icon.svg": svg}), {"name": "dsh-a", "icon": "icon.svg"}, inline=1
    )
    assert result["iconFile"].path.startswith("icons/")
    assert result["iconFile"].path.endswith(".svg")


@pytest.mark.asyncio
async def test_icon_rejections() -> None:
    for manifest, files in [
        ({"name": "dsh-a", "icon": "https://x/icon.svg"}, tree({})),
        ({"name": "dsh-a", "icon": "../icon.svg"}, tree({})),
        ({"name": "dsh-a", "icon": "icon.txt"}, tree({"icon.txt": "x"})),
        ({"name": "dsh-a", "icon": "icon.svg"}, tree({})),
        (
            {"name": "dsh-a", "icon": "icon.svg"},
            tree({"icon.svg": "x" * (256 * 1024 + 1)}),
        ),
    ]:
        result = await display(files, manifest)
        assert "icon" not in result["display"]
        assert result["warnings"]
