# ruff: noqa: E501, E731, PLC0415, PLR0917, PTH110, PTH118
"""Turn a source list into a validated format-1 index.

Ports ``apps/plugin-market-generator/src/generate.ts``. npm and Git access are
injected as a ``SourceReader`` so the generator is probeable offline.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from typing import Any, Protocol

from mth_components.plugin_market_generator.files import (
    PackageFiles,
    read_json_file,
    write_if_changed,
)
from mth_components.plugin_market_generator.market_index import (
    parse_market_index,
    semver_key,
)
from mth_components.plugin_market_generator.metadata import (
    GENERATED_ICON,
    IconFile,
    read_display_metadata,
)
from mth_components.plugin_market_generator.metrics import (
    METRIC_DECLARATIONS,
    metric_reader,
)
from mth_components.plugin_market_generator.packages import (
    DshRangeError,
    dsh_range,
    is_bundle,
    is_private,
    read_manifest,
)

CACHE_VERSION = 8
MISSING = object()
VALIDATION_URL = "https://index.invalid/index.json"
RELEASE_TAG = re.compile(r"^(?:(?P<name>.+)@|v)?(?P<version>[^@]+)$")


class SourceReader(Protocol):
    """Registry and repository access injected into the generator."""

    async def packument(self, name: str) -> dict[str, Any]: ...

    async def tarball(
        self, name: str, version: str, dist: dict[str, Any]
    ) -> tuple[PackageFiles, dict[str, Any]]: ...

    async def refs(self, url: str) -> tuple[str, dict[str, str]]: ...

    async def tree(self, commit: str, path: str) -> PackageFiles: ...

    async def committed(self, commit: str) -> int: ...

    async def fetch(self, commits: list[str]) -> None: ...


def cache_key(value: str) -> str:
    """Hash a cache identity into 24 hexadecimal characters."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _invalid(plugins: Any) -> str | None:
    try:
        parse_market_index(
            {"format": 1, "title": "check", "plugins": plugins}, VALIDATION_URL
        )
        return None
    except Exception as error:
        return str(error)


def entry_of(name: str, releases: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine releases of one package into an entry from the highest version."""
    sorted_releases = sorted(
        releases, key=lambda r: semver_key(r["version"]["version"]), reverse=True
    )
    display = sorted_releases[0].get("display", {}) if sorted_releases else {}
    result: dict[str, Any] = {"name": name}
    for key in ("title", "description", "icon", "author", "homepage", "repository"):
        if key in display:
            result[key] = display[key]
    if "metadata" in display:
        result["metadata"] = display["metadata"]
    result["versions"] = [release["version"] for release in sorted_releases]
    return result


class Cache:
    """Result cache: records are used only when the index format accepts them."""

    def __init__(self, directory: str) -> None:
        self.directory = directory

    def file(self, *identity: Any) -> str:
        """Return the result file for an immutable identity."""
        return os.path.join(
            self.directory,
            "results",
            f"{cache_key(json.dumps([CACHE_VERSION, *identity]))}.json",
        )

    def usable(self, plugins: Any) -> bool:
        """Whether cached plugins still validate and their icon files exist."""
        if _invalid(plugins) is not None or not isinstance(plugins, list):
            return False
        for plugin in plugins:
            icon = plugin.get("icon")
            if icon is None or icon.startswith("data:"):
                continue
            if not icon.startswith("icons/") or not GENERATED_ICON.fullmatch(
                icon[len("icons/") :]
            ):
                return False
            if not os.path.exists(os.path.join(self.directory, icon)):
                return False
        return True

    def plugins(self, file: str) -> list[dict[str, Any]] | None:
        """Read cached plugins when usable."""
        plugins = (read_json_file(file) or {}).get("plugins")
        return plugins if self.usable(plugins) else None

    def display(self, file: str) -> dict[str, Any] | None:
        """Read cached display metadata when usable."""
        display = (read_json_file(file) or {}).get("display")
        if display is None:
            return None
        minimal = {
            **display,
            "name": "placeholder",
            "versions": [
                {"version": "0.0.0", "publishTimestamp": 0, "source": {"type": "npm"}}
            ],
        }
        return display if self.usable([minimal]) else None

    def release(self, file: str) -> dict[str, Any] | None:
        """Read a cached release, None for a cached absence."""
        record = read_json_file(file)
        if record is None:
            return None  # pragma: no cover
        release = record.get("release")
        if release is None:
            return None
        return release if self.usable([entry_of(release["name"], [release])]) else None

    def write(self, file: str, value: dict[str, Any], icons: list[IconFile]) -> None:
        """Write icons and the result record when changed."""
        for icon in icons:
            write_if_changed(os.path.join(self.directory, icon.path), icon.bytes)
        write_if_changed(file, f"{json.dumps(value)}\n")


def _range_ok(manifest: dict[str, Any]) -> tuple[bool, str | None]:
    result = dsh_range(manifest)
    if isinstance(result, DshRangeError):
        return False, str(result)
    return True, None


def _release_of(
    name: str,
    manifest: dict[str, Any],
    version: str,
    published: int,
    source: dict[str, str],
    warn: Any,
) -> dict[str, Any] | None:
    okay, problem = _range_ok(manifest)
    if not okay:
        warn(f"{name}@{version} skipped: {problem}")
        return None
    range_value = dsh_range(manifest)
    version_value: dict[str, Any] = {
        "version": version,
        "publishTimestamp": published,
        "source": source,
    }
    if isinstance(range_value, str):
        version_value["engines"] = {"dsh": range_value}
    release = {"name": name, "version": version_value}
    problem = _invalid([entry_of(name, [release])])
    if problem is not None:
        warn(f"{name}@{version} skipped: {problem.replace('$.plugins[0]', 'entry')}")
        return None
    return release


async def _read_display(
    files: PackageFiles,
    manifest: dict[str, Any],
    label: str,
    options: dict[str, Any],
    icons: list[IconFile],
) -> dict[str, Any]:
    result = await read_display_metadata(
        files,
        manifest,
        inline_bytes=options["inlineIconBytes"],
        warn=lambda message: options["warn"](f"{label}: {message}"),
    )
    if "iconFile" in result:
        icons.append(result["iconFile"])
    return result["display"]  # type: ignore


async def read_npm(
    source: dict[str, str],
    options: dict[str, Any],
    cache: Cache,
) -> list[dict[str, Any]]:
    """Read every listable bundle version of one npm package."""
    packument = await options["reader"].packument(source["name"])
    npm_source = {
        "type": "npm",
        **({"registry": options["registry"]} if options["recordRegistry"] else {}),
    }
    warn = lambda message: options["warn"](f"{source['line']}: {message}")
    releases: list[dict[str, Any]] = []
    for version, manifest in (packument.get("versions") or {}).items():
        published = (packument.get("time") or {}).get(version)
        deprecated = isinstance(manifest.get("deprecated"), str) and bool(
            manifest["deprecated"]
        )
        if (
            deprecated
            or is_private(manifest)
            or not is_bundle(manifest)
            or not isinstance(published, str)
        ):
            continue
        import datetime

        timestamp = int(
            datetime.datetime.fromisoformat(
                published.replace("Z", "+00:00")
            ).timestamp()
        )
        release = _release_of(
            source["name"], manifest, version, timestamp, npm_source, warn
        )
        if release is not None:
            releases.append(release)
    highest = (
        entry_of(source["name"], releases)["versions"][0]["version"]
        if releases
        else None
    )
    if highest is None:
        warn(
            "no published version that is neither deprecated nor private declares dsh.bundle"
        )
        return []
    file = cache.file(
        "npm",
        options["registry"],
        options["inlineIconBytes"],
        source["name"],
        sorted(release["version"]["version"] for release in releases),
    )
    cached = cache.plugins(file)
    if cached is not None:
        return cached
    dist = (packument.get("versions") or {}).get(highest, {}).get("dist", {})
    files, manifest = await options["reader"].tarball(source["name"], highest, dist)
    icons: list[IconFile] = []
    display = await _read_display(
        files, manifest, f"{source['name']}@{highest}", options, icons
    )
    plugins = [
        entry_of(
            source["name"],
            [
                {**release, "display": display}
                if release["version"]["version"] == highest
                else release
                for release in releases
            ],
        )
    ]
    cache.write(file, {"plugins": plugins}, icons)
    return plugins


def _release_tag(tag: str, commit: str) -> dict[str, str] | None:
    match = RELEASE_TAG.fullmatch(tag)
    if match is None:
        return None
    version = match.group("version")
    if semver_valid(version) is False:
        return None
    return {
        "tag": tag,
        "commit": commit,
        "version": version,
        **({"name": match.group("name")} if match.group("name") else {}),
    }


def semver_valid(version: str) -> bool:
    """Whether a version is an exact SemVer value."""
    from mth_components.plugin_market_generator.market_index import SEMVER

    return SEMVER.fullmatch(version) is not None


async def read_git(
    source: dict[str, str], options: dict[str, Any], cache: Cache
) -> list[dict[str, Any]]:
    """Read bundle packages at release tags and the default branch of one repository."""
    reader = options["reader"]
    head, tag_refs = await reader.refs(source["url"])
    tags = [
        tagged
        for tag, commit in tag_refs.items()
        if (tagged := _release_tag(tag, commit)) is not None
    ]
    file = cache.file(
        "git",
        options["inlineIconBytes"],
        source["url"],
        head,
        [[t["tag"], t["commit"]] for t in tags],
    )
    cached = cache.plugins(file)
    if cached is not None:
        return cached
    warn = lambda message: options["warn"](f"{source['line']}: {message}")
    warn_unused = lambda message: None
    del warn_unused
    head_files = await reader.tree(head, "")
    packages = await _head_packages(head_files, warn)
    units = [
        *[
            {
                "path": found["path"],
                "commit": tag["commit"],
                "version": tag["version"],
                "rank": 0 if tag.get("name") else 1,
                "name": found["name"],
                "file": cache.file(
                    "release",
                    options["inlineIconBytes"],
                    source["url"],
                    tag["commit"],
                    found["path"],
                ),
            }
            for tag in tags
            for found in packages
            if tag.get("name") in (None, found["name"])
        ],
        *[
            {
                "path": found["path"],
                "commit": head,
                "version": None,
                "rank": 2,
                "name": found["name"],
                "file": cache.file(
                    "release",
                    options["inlineIconBytes"],
                    source["url"],
                    head,
                    found["path"],
                ),
            }
            for found in packages
        ],
    ]

    def cached_release(file: str) -> Any:
        record = read_json_file(file)
        if not isinstance(record, dict) or "release" not in record:
            return MISSING
        release = record["release"]
        if release is None:
            return None
        try:
            if cache.usable([entry_of(release["name"], [release])]):
                return release
        except Exception:
            return MISSING
        return MISSING  # pragma: no cover

    known = {unit["file"]: cached_release(unit["file"]) for unit in units}
    await reader.fetch(
        [unit["commit"] for unit in units if known[unit["file"]] is MISSING]
    )
    releases: dict[str, dict[str, Any] | None] = {}
    candidates: list[dict[str, Any]] = []
    for unit in units:
        if unit["file"] in releases:
            release = releases[unit["file"]]
        elif known[unit["file"]] is not MISSING:
            release = known[unit["file"]]
        else:
            release = await _read_release(reader, cache, unit, source, options, warn)
            releases[unit["file"]] = release
        if (
            release is not None
            and release["name"] == unit["name"]
            and (unit["version"] or release["version"]["version"])
            == release["version"]["version"]
        ):
            candidates.append(
                {"release": release, "rank": unit["rank"], "path": unit["path"]}
            )
    candidates.sort(
        key=lambda c: (c["rank"], c["release"]["version"]["publishTimestamp"])
    )
    chosen: dict[str, dict[str, dict[str, Any]]] = {
        found["name"]: {} for found in packages
    }
    for candidate in candidates:
        versions = chosen.setdefault(candidate["release"]["name"], {})
        versions.setdefault(candidate["release"]["version"]["version"], candidate)
    entries: list[dict[str, Any]] = []
    for name, versions in chosen.items():
        highest = entry_of(name, [choice["release"] for choice in versions.values()])[
            "versions"
        ][0]
        path = next(
            choice["path"]
            for choice in versions.values()
            if choice["release"]["version"]["version"] == highest["version"]
        )
        display = await _read_git_display(
            reader,
            cache,
            options,
            highest["source"]["commit"],
            path,
            name,
            highest["version"],
            warn,
        )
        listed = [
            {**choice["release"], "display": display}
            if choice["release"]["version"]["version"] == highest["version"]
            else choice["release"]
            for choice in versions.values()
        ]
        entries.append(entry_of(name, listed))
    cache.write(file, {"plugins": entries}, [])
    return entries


async def _read_release(
    reader: SourceReader,
    cache: Cache,
    unit: dict[str, Any],
    source: dict[str, str],
    options: dict[str, Any],
    warn: Any,
) -> dict[str, Any] | None:
    try:
        files = await reader.tree(unit["commit"], unit["path"])
        manifest = await read_manifest(files, "")
        git_source = {
            "type": "git",
            "url": source["url"],
            "commit": unit["commit"],
            **({"path": unit["path"]} if unit["path"] else {}),
        }
        if (
            is_bundle(manifest)
            and not is_private(manifest)
            and isinstance(manifest.get("name"), str)  # type: ignore
            and isinstance(manifest.get("version"), str)  # type: ignore
        ):
            release = _release_of(
                manifest["name"],  # type: ignore
                manifest,  # type: ignore
                manifest["version"],  # type: ignore
                await reader.committed(unit["commit"]),
                git_source,
                warn,
            )
        else:
            release = None
    except Exception as error:
        warn(f"{unit['commit']}:{unit['path']} skipped: {error}")
        release = None
    cache.write(unit["file"], {"release": release}, [])
    return release


async def _read_git_display(
    reader: SourceReader,
    cache: Cache,
    options: dict[str, Any],
    commit: str,
    path: str,
    name: str,
    version: str,
    warn: Any,
) -> dict[str, Any]:
    file = cache.file(
        "display",
        options["inlineIconBytes"],
        options.get("source_url", ""),
        commit,
        path,
    )
    cached = cache.display(file)
    if cached is not None:
        return cached
    files = await reader.tree(commit, path)
    icons: list[IconFile] = []
    display = await _read_display(
        files, await read_manifest(files, "") or {}, f"{name}@{version}", options, icons
    )
    cache.write(file, {"display": display}, icons)
    return display


async def _head_packages(files: PackageFiles, warn: Any) -> list[dict[str, str]]:
    from mth_components.plugin_market_generator.packages import find_bundle_packages

    paths = await find_bundle_packages(files, warn)
    if not paths:
        warn("no package declares dsh.bundle")
    packages: list[dict[str, str]] = []
    privates = 0
    for path in paths:
        manifest = await read_manifest(files.within(path), "")
        if is_private(manifest):
            privates += 1
        elif manifest is not None and isinstance(manifest.get("name"), str):
            packages.append({"path": path, "name": manifest["name"]})
        else:
            warn(f"{path}/package.json has no name")
    if privates > 0 and privates == len(paths):
        warn("every package that declares dsh.bundle is private")
    return packages


async def _map_limited(items: list[Any], limit: int, work: Any) -> list[Any]:
    results: list[Any] = [None] * len(items)
    next_index = 0

    async def worker() -> None:
        nonlocal next_index
        while next_index < len(items):
            index = next_index
            next_index += 1
            results[index] = await work(items[index], index)

    await asyncio.gather(*(worker() for _ in range(min(limit, len(items)))))
    return results


async def generate(options: dict[str, Any]) -> dict[str, Any]:
    """Generate one validated format-1 index from a source list."""
    cache = Cache(options["cacheDir"])
    failed: list[str | None] = [None] * len(options["sources"])

    async def read_source(
        source: dict[str, str], position: int
    ) -> list[dict[str, Any]]:
        last_file = os.path.join(
            options["cacheDir"],
            "last",
            f"{cache_key(json.dumps([CACHE_VERSION, options['registry'], options['inlineIconBytes'], source['line']]))}.json",
        )
        try:
            plugins = (
                await read_npm(source, options, cache)
                if source["kind"] == "npm"
                else await read_git(source, options, cache)
            )
            cache.write(last_file, {"plugins": plugins}, [])
            return plugins
        except Exception as error:
            message = f"{source['line']}: {error}"
            last = cache.plugins(last_file)
            failed[position] = message
            options["warn"](
                message
                if last is None
                else f"{message}; keeping the last successful result"
            )
            return last or []

    results = await _map_limited(
        options["sources"], options["concurrency"], read_source
    )
    names: set[str] = set()
    plugins: list[dict[str, Any]] = []
    icons: dict[str, str] = {}
    for entry in [item for group in results for item in group]:
        if entry["name"] in names:
            options["warn"](
                f"{entry['name']}: listed by more than one source; keeping the first"
            )
            continue
        names.add(entry["name"])
        plugins.append(entry)
        if isinstance(entry.get("icon"), str) and entry["icon"].startswith("icons/"):
            icons[entry["icon"]] = os.path.join(options["cacheDir"], entry["icon"])
    reader = metric_reader(
        options["registry"],
        options["warn"],
        options.get("githubToken"),
        options.get("http_get"),
    )
    measured = await _map_limited(
        plugins, options["concurrency"], lambda entry, _: reader(entry)
    )
    sort_keys = {
        key: METRIC_DECLARATIONS[key]
        for key in METRIC_DECLARATIONS
        if any(
            key in entry.get("metadata", {}).get("sortKeys", {}) for entry in measured
        )
    }
    index: dict[str, Any] = {
        "format": 1,
        "title": options["title"],
        "plugins": measured,
        **(
            {"description": options["description"]}
            if options.get("description") is not None
            else {}
        ),
        **({"metadata": {"sortKeys": sort_keys}} if sort_keys else {}),
    }
    parse_market_index(index, VALIDATION_URL)
    return {
        "index": index,
        "icons": icons,
        "failures": [f for f in failed if f is not None],
    }


__all__ = [
    "CACHE_VERSION",
    "Cache",
    "SourceReader",
    "cache_key",
    "entry_of",
    "generate",
    "read_git",
    "read_npm",
    "semver_valid",
]
