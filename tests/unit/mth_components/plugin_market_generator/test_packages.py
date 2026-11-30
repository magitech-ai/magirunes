# ruff: noqa: E501, PLC0415
"""Behavioral equivalence for manifest reading and bundle discovery."""

from __future__ import annotations

import asyncio

import pytest

from mth_components.plugin_market_generator.files import (
    resolve_path,
    tree,
)
from mth_components.plugin_market_generator.packages import (
    DshRangeError,
    dsh_range,
    find_bundle_packages,
    is_bundle,
    is_private,
    read_manifest,
)


def bundle(name: str, extra: object = None) -> str:
    import json

    return json.dumps(
        {
            "name": name,
            "version": "1.0.0",
            "dsh": {"bundle": {"patch": "./cordis.patch.yml"}},
            **(extra or {}),
        }
    )


def test_is_bundle_and_private() -> None:
    values = [
        {"patch": "a.yml"},
        {"patch": ["a.yml", "b.yml"]},
        {"patch": []},
        {"patch": [1]},
        {},
        [],
        None,
        "a.yml",
    ]
    assert [is_bundle({"dsh": {"bundle": v}}) for v in values] == [
        True,
        True,
        True,
        False,
        False,
        False,
        False,
        False,
    ]
    assert is_bundle(None) is False
    assert [is_private({"private": v}) for v in (True, "true", False, 1, None)] == [
        True,
        False,
        False,
        False,
        False,
    ]
    assert is_private(None) is False


@pytest.mark.parametrize(
    "manifest,expected",
    [
        (
            {
                "engines": {"dsh": ">=0.2.0"},
                "peerDependencies": {"@deepseek-ai/dsh": "1"},
            },
            ">=0.2.0",
        ),
        (
            {
                "peerDependencies": {
                    "react": "18",
                    "@deepseek-ai/dsh-agent": "workspace:*",
                    "@deepseek-ai/dsh": "*",
                }
            },
            None,
        ),
        ({"engines": {"dsh": " * "}}, None),
        ({"engines": {"node": "22"}, "peerDependencies": []}, None),
        (
            {
                "peerDependencies": {
                    "@deepseek-ai/dsh-a": "^0.2.0 || ^0.3.0",
                    "@deepseek-ai/dsh-b": ">=0.2.1",
                    "@deepseek-ai/dsh-c": ">=0.2.1",
                    "@deepseek-ai/dsh-d": "<1 ||",
                }
            },
            ">=0.2.0 <0.3.0-0 >=0.2.1 || >=0.3.0 <0.4.0-0 >=0.2.1",
        ),
        (
            {
                "peerDependencies": {
                    "@deepseek-ai/dsh": "1.0.0 - 2.0.0",
                    "@deepseek-ai/dsh-x": ">=1.5.0 || <0.5.0",
                }
            },
            ">=1.0.0-0 <2.0.1-0 >=1.5.0",
        ),
        ({"peerDependencies": {"@deepseek-ai/dsh": "^0.2.0-rc.1"}}, "^0.2.0-rc.1"),
        (
            {
                "peerDependencies": {
                    "@deepseek-ai/dsh": ">=0.1.0 || *",
                    "@deepseek-ai/dsh-x": "^0.2.0 || *",
                }
            },
            None,
        ),
        (
            {
                "peerDependencies": {
                    "@deepseek-ai/dsh": "*",
                    "@deepseek-ai/dsh-x": ">=0",
                }
            },
            None,
        ),
        (
            {
                "peerDependencies": {
                    "@deepseek-ai/dsh-llm": "*",
                    "@deepseek-ai/dsh-x": "*",
                }
            },
            None,
        ),
    ],
)
def test_dsh_range(manifest: dict, expected: str | None) -> None:
    assert dsh_range(manifest) == expected


@pytest.mark.parametrize(
    "manifest,message",
    [
        (
            {"engines": {"dsh": ">1 <1"}},
            "no DSH version satisfies the DSH range: >1 <1",
        ),
        (
            {
                "peerDependencies": {
                    "@deepseek-ai/dsh": "^0.1.0",
                    "@deepseek-ai/dsh-x": "^0.2.0",
                }
            },
            "no DSH version satisfies every DSH peer range: ^0.1.0, ^0.2.0",
        ),
        (
            {
                "peerDependencies": {
                    "@deepseek-ai/dsh": "<0.1.0",
                    "@deepseek-ai/dsh-x": ">=0.2.0",
                }
            },
            "no DSH version satisfies every DSH peer range: <0.1.0, >=0.2.0",
        ),
        (
            {"peerDependencies": {"@deepseek-ai/dsh-a": "workspace:>=1"}},
            'DSH range "workspace:>=1" is not a valid SemVer range',
        ),
        (
            {"engines": {"dsh": "not a range"}},
            "no DSH version satisfies the DSH range: not a range",
        ),
    ],
)
def test_dsh_range_errors(manifest: dict, message: str) -> None:
    result = dsh_range(manifest)
    assert isinstance(result, DshRangeError)
    if message:
        assert str(result) == message


def test_dsh_range_alternative_limit() -> None:
    wide = {
        f"@deepseek-ai/dsh-{peer}": " || ".join(
            f">=0.{minor}.{peer}" for minor in range(10)
        )
        for peer in range(3)
    }
    result = dsh_range({"peerDependencies": wide})
    assert isinstance(result, DshRangeError)
    assert "more than 256 alternatives" in str(result)


def test_package_files_resolution() -> None:
    assert [
        resolve_path("", "./a/b"),
        resolve_path("a", "../c"),
        resolve_path("a", "../.."),
        resolve_path("", "/etc/passwd"),
        resolve_path("a", "."),
        resolve_path("", "x/"),
    ] == ["a/b", "c", None, None, "a", "x"]


def test_package_files_tree() -> None:
    files = tree({"a/x.json": "1", "a/b/y.json": "2", "z": "3"})
    assert files.directories("") == ["a"]
    assert files.file_names("") == ["z"]
    assert files.file_names("a") == ["x.json"]
    assert files.directories("missing") == []
    assert asyncio.run(files.within("").read("z")) == b"3"
    assert asyncio.run(files.within("a").read("b/y.json")) == b"2"
    assert asyncio.run(files.read("missing")) is None


@pytest.mark.asyncio
async def test_find_bundle_root_and_workspaces() -> None:
    assert await find_bundle_packages(
        tree(
            {
                "package.json": bundle("root", {"workspaces": ["packages/*"]}),
                "packages/a/package.json": bundle("a"),
            }
        )
    ) == [""]
    import json

    files = tree(
        {
            "package.json": json.dumps(
                {
                    "name": "mono",
                    "private": True,
                    "workspaces": {"packages": ["plugins/*"]},
                }
            ),
            "pnpm-workspace.yaml": 'packages:\n  - tools/**\n  - single\n  - "!plugins/excluded"\n  - missing\n',
            "plugins/a/package.json": bundle("a"),
            "plugins/lib/package.json": json.dumps({"name": "lib", "version": "1.0.0"}),
            "tools/group/b/package.json": bundle("b"),
            "single/package.json": bundle("single"),
            "other/package.json": bundle("other"),
        }
    )
    warnings: list[str] = []
    assert await find_bundle_packages(files, warnings.append) == [
        "plugins/a",
        "single",
        "tools/group/b",
    ]
    assert warnings == ['workspace glob "missing" matches no directory']


@pytest.mark.asyncio
async def test_find_bundle_scan_and_manifest() -> None:
    files = tree(
        {
            "dsh-pet/package.json": bundle("pet"),
            "dsh-pet/runtime/helper/package.json": bundle("nested"),
            "plugins/dsh/package.json": bundle("dsh"),
            "a/b/c/package.json": bundle("deep"),
            "a/b/c/d/package.json": bundle("under"),
            "x/y/z/w/package.json": bundle("too-deep"),
            "examples/template/package.json": bundle("example"),
            "node_modules/x/package.json": bundle("dependency"),
            ".hidden/package.json": bundle("hidden"),
            "broken/package.json": "{",
            "array/package.json": "[]",
        }
    )
    assert await find_bundle_packages(files) == ["a/b/c", "dsh-pet", "plugins/dsh"]
    assert await read_manifest(files, "broken") is None
    assert await read_manifest(files, "array") is None
    assert await read_manifest(files, "missing") is None


@pytest.mark.asyncio
async def test_find_bundle_malformed_workspace() -> None:
    files = tree(
        {
            "pnpm-workspace.yaml": "packages: [",
            "package.json": '{"workspaces":["../x","missing/*"]}',
            "p/package.json": bundle("p"),
        }
    )
    assert await find_bundle_packages(files) == ["p"]
    assert await find_bundle_packages(
        tree(
            {
                "pnpm-workspace.yaml": "packages: p",
                "p/package.json": bundle("p"),
            }
        )
    ) == ["p"]
