# ruff: noqa: E501, PLC0415, RUF012
"""Behavioral equivalence for generation, caching and the CLI, using injected transports."""

from __future__ import annotations

import json

import pytest

from mth_components.plugin_market_generator import cli
from mth_components.plugin_market_generator.files import tree, write_if_changed
from mth_components.plugin_market_generator.generate import (
    Cache,
    cache_key,
    entry_of,
    generate,
    read_npm,
)
from mth_components.plugin_market_generator.metrics import metric_reader


class FakeReader:
    def __init__(self) -> None:
        self.packuments: dict[str, dict] = {}
        self.tarballs: dict[tuple[str, str], tuple[object, dict]] = {}
        self.refs_value: tuple[str, dict[str, str]] = ("a" * 40, {})
        self.trees: dict[tuple[str, str], object] = {}
        self.commits: dict[str, int] = {}
        self.fetched: list[str] = []

    async def packument(self, name: str) -> dict:
        return self.packuments[name]

    async def tarball(self, name: str, version: str, dist: dict) -> tuple[object, dict]:
        return self.tarballs[name, version]

    async def refs(self, url: str) -> tuple[str, dict[str, str]]:
        return self.refs_value

    async def tree(self, commit: str, path: str) -> object:
        key = (commit, path)
        if key not in self.trees:
            raise FileNotFoundError(f"no tree {key}")
        return self.trees[key]

    async def committed(self, commit: str) -> int:
        return self.commits.get(commit, 100)

    async def fetch(self, commits: list[str]) -> None:
        self.fetched.extend(commits)


def manifest(name: str, version: str, extra: dict | None = None) -> dict:
    return {
        "name": name,
        "version": version,
        "dsh": {"bundle": {"patch": "./cordis.patch.yml"}},
        "description": f"Description of {name}",
        **(extra or {}),
    }


def options(reader: FakeReader, directory: str, **overrides: object) -> dict:
    result: dict = {
        "sources": [],
        "cacheDir": directory,
        "registry": "https://registry.npmjs.org/",
        "recordRegistry": False,
        "title": "Market",
        "inlineIconBytes": 16384,
        "limits": {"timeoutMs": 1000, "maxTarballBytes": 100000},
        "concurrency": 4,
        "warn": lambda message: None,
        "reader": reader,
    }
    result.update(overrides)
    return result


def test_cache_key_and_entries(tmp_path: object) -> None:
    assert len(cache_key("x")) == 24
    cache = Cache(str(tmp_path))  # type: ignore[arg-type]
    file = cache.file("npm", "r", 1, "n", ["1.0.0"])
    assert "/results/" in file and file.endswith(".json")
    release = {
        "name": "dsh-a",
        "version": {
            "version": "1.0.0",
            "publishTimestamp": 1,
            "source": {"type": "npm"},
        },
    }
    assert entry_of("dsh-a", [release])["versions"] == [release["version"]]


def test_write_if_changed(tmp_path: object) -> None:
    import pathlib

    path = str(pathlib.Path(str(tmp_path)) / "x.json")
    assert write_if_changed(path, "a") is True
    assert write_if_changed(path, "a") is False
    assert write_if_changed(path, "b") is True


@pytest.mark.asyncio
async def test_read_npm_maps_versions(tmp_path: object) -> None:
    reader = FakeReader()
    reader.packuments["dsh-a"] = {
        "versions": {
            "1.0.0": manifest("dsh-a", "1.0.0"),
            "2.0.0": manifest("dsh-a", "2.0.0"),
            "3.0.0": {**manifest("dsh-a", "3.0.0"), "deprecated": "old"},
            "4.0.0": {**manifest("dsh-a", "4.0.0"), "private": True},
            "5.0.0": {"name": "dsh-a", "version": "5.0.0"},
        },
        "time": {"1.0.0": "2026-01-01T00:00:00Z", "2.0.0": "2026-02-01T00:00:00Z"},
    }
    files = tree(
        {
            "package.json": json.dumps(manifest("dsh-a", "2.0.0")),
            "locale/en.json": json.dumps({"meta": {"title": "Alpha"}}),
        }
    )
    reader.tarballs["dsh-a", "2.0.0"] = (files, manifest("dsh-a", "2.0.0"))
    warnings: list[str] = []
    entries = await read_npm(
        {"kind": "npm", "line": "dsh-a", "name": "dsh-a"},
        options(reader, str(tmp_path), warn=warnings.append),
        Cache(str(tmp_path)),  # type: ignore[arg-type]
    )
    assert len(entries) == 1
    assert entries[0]["name"] == "dsh-a"
    assert [v["version"] for v in entries[0]["versions"]] == ["2.0.0", "1.0.0"]
    assert entries[0]["title"] == "Alpha"
    assert warnings == []


@pytest.mark.asyncio
async def test_read_npm_reports_no_bundles(tmp_path: object) -> None:
    reader = FakeReader()
    reader.packuments["dsh-a"] = {
        "versions": {"1.0.0": {"name": "dsh-a", "version": "1.0.0"}},
        "time": {"1.0.0": "2026-01-01T00:00:00Z"},
    }
    warnings: list[str] = []
    entries = await read_npm(
        {"kind": "npm", "line": "dsh-a", "name": "dsh-a"},
        options(reader, str(tmp_path), warn=warnings.append),
        Cache(str(tmp_path)),  # type: ignore[arg-type]
    )
    assert entries == []
    assert any("no published version" in message for message in warnings)


@pytest.mark.asyncio
async def test_generate_end_to_end(tmp_path: object) -> None:
    import pathlib

    reader = FakeReader()
    reader.packuments["dsh-a"] = {
        "versions": {"1.0.0": manifest("dsh-a", "1.0.0")},
        "time": {"1.0.0": "2026-01-01T00:00:00Z"},
    }
    reader.tarballs["dsh-a", "1.0.0"] = (
        tree({"package.json": json.dumps(manifest("dsh-a", "1.0.0"))}),
        manifest("dsh-a", "1.0.0"),
    )
    result = await generate(
        options(
            reader,
            str(tmp_path),
            sources=[{"kind": "npm", "line": "dsh-a", "name": "dsh-a"}],
        )
    )
    assert result["index"]["format"] == 1
    assert result["index"]["title"] == "Market"
    assert [p["name"] for p in result["index"]["plugins"]] == ["dsh-a"]
    assert result["failures"] == []
    index_file = pathlib.Path(str(tmp_path)) / "last"
    assert index_file.exists()

    again = await generate(
        options(
            reader,
            str(tmp_path),
            sources=[{"kind": "npm", "line": "dsh-a", "name": "dsh-a"}],
        )
    )
    assert again["index"] == result["index"]


@pytest.mark.asyncio
async def test_generate_keeps_last_result_on_failure(tmp_path: object) -> None:
    reader = FakeReader()
    reader.packuments["dsh-a"] = {
        "versions": {"1.0.0": manifest("dsh-a", "1.0.0")},
        "time": {"1.0.0": "2026-01-01T00:00:00Z"},
    }
    reader.tarballs["dsh-a", "1.0.0"] = (
        tree({"package.json": json.dumps(manifest("dsh-a", "1.0.0"))}),
        manifest("dsh-a", "1.0.0"),
    )
    first = await generate(
        options(
            reader,
            str(tmp_path),
            sources=[{"kind": "npm", "line": "dsh-a", "name": "dsh-a"}],
        )
    )
    del reader.packuments["dsh-a"]
    warnings: list[str] = []
    result = await generate(
        options(
            reader,
            str(tmp_path),
            sources=[{"kind": "npm", "line": "dsh-a", "name": "dsh-a"}],
            warn=warnings.append,
        )
    )
    assert [p["name"] for p in result["index"]["plugins"]] == ["dsh-a"]
    assert len(result["failures"]) == 1
    assert any("keeping the last successful result" in message for message in warnings)
    assert first["index"]["plugins"][0]["name"] == "dsh-a"


@pytest.mark.asyncio
async def test_generate_git_and_metrics(tmp_path: object) -> None:
    reader = FakeReader()
    head = "a" * 40
    reader.refs_value = (head, {"v1.0.0": "b" * 40})
    package = manifest("dsh-g", "1.0.0")
    for commit in (head, "b" * 40):
        reader.trees[commit, ""] = tree({"package.json": json.dumps(package)})
    reader.commits[head] = 200
    reader.commits["b" * 40] = 100
    warnings: list[str] = []

    async def http_get(url: str, headers: dict | None) -> object:
        class Response:
            status_code = 200
            payload = {"downloads": 42, "stargazers_count": 7}

        return Response()

    result = await generate(
        options(
            reader,
            str(tmp_path),
            sources=[
                {
                    "kind": "git",
                    "line": "https://github.com/o/r",
                    "url": "https://github.com/o/r",
                }
            ],
            warn=warnings.append,
            githubToken="token",
            http_get=http_get,
        )
    )
    assert [p["name"] for p in result["index"]["plugins"]] == ["dsh-g"]
    assert "github_stars" in result["index"]["metadata"]["sortKeys"]
    assert reader.fetched


@pytest.mark.asyncio
async def test_metric_reader_failures(tmp_path: object) -> None:
    warnings: list[str] = []

    async def failing(url: str, headers: dict | None) -> object:
        raise RuntimeError("offline")

    reader = metric_reader(
        "https://registry.npmjs.org/", warnings.append, http_get=failing
    )
    entry = {"name": "dsh-a", "versions": [{"source": {"type": "npm"}}], "metadata": {}}
    assert await reader(entry) is entry
    assert any("offline" in w for w in warnings)


def test_cli_help_and_errors(capsys: object) -> None:
    assert cli.main(["--help"]) == 0
    assert "--inline-icon-bytes <n>" in capsys.readouterr().out  # type: ignore[attr-defined]
    assert cli.main(["--input", "x", "--output", "y", "--title", "T", "--bogus"]) == 2
    assert "unknown option" in capsys.readouterr().err  # type: ignore[attr-defined]
    assert cli.main(["--input", "x"]) == 2
    assert "required option" in capsys.readouterr().err  # type: ignore[attr-defined]


def test_cli_integer_validation(capsys: object) -> None:
    required = ["--input", "list", "--output", "index.json", "--title", "T"]
    assert cli.main([*required, "--inline-icon-bytes", "32769"]) == 2
    assert "up to 32768" in capsys.readouterr().err  # type: ignore[attr-defined]
    assert cli.main([*required, "--concurrency", "1.5"]) == 2
    assert "positive integer" in capsys.readouterr().err  # type: ignore[attr-defined]


def test_cli_run(tmp_path: object, monkeypatch: object, capsys: object) -> None:
    import pathlib

    root = pathlib.Path(str(tmp_path))
    (root / "list.txt").write_text("dsh-a\n")
    monkeypatch.chdir(root)  # type: ignore[attr-defined]
    monkeypatch.setenv("INIT_CWD", str(root))  # type: ignore[attr-defined]

    async def fake_generate(options: dict) -> dict:
        return {
            "index": {"format": 1, "title": "T", "plugins": []},
            "icons": {},
            "failures": [],
        }

    monkeypatch.setattr(cli, "generate", fake_generate)  # type: ignore[attr-defined]
    assert (
        cli.main(["--input", "list.txt", "--output", "index.json", "--title", "T"]) == 0
    )
    assert (root / "index.json").is_file()
    assert "0 plugin(s)" in capsys.readouterr().out  # type: ignore[attr-defined]
