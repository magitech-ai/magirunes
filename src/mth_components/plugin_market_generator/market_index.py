# ruff: noqa: E501, PLR0912
"""Format-1 plugin market index validation.

Ports ``packages/util/plugin-market-index/src/index.ts`` from the pinned dsh
reference. The validator is shared by the source parser, the generator and the
final index check.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

MAX_INLINE_ICON_BYTES = 32 * 1024
NUMERIC = r"(?:0|[1-9]\d*)"
PRERELEASE_PART = rf"(?:{NUMERIC}|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
SEMVER = re.compile(
    rf"^{NUMERIC}\.{NUMERIC}\.{NUMERIC}(?:-{PRERELEASE_PART}(?:\.{PRERELEASE_PART})*)?(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$"
)
PACKAGE_NAME = re.compile(r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$")
PACKAGE_NAME_MAX_LENGTH = 214
COMMIT = re.compile(r"^[0-9a-f]{40}$")
PATH_SEGMENT = re.compile(r"^[A-Za-z0-9._@+-]+$")
LANGUAGE_ID = re.compile(r"^[a-z]{2,8}(?:-[a-z0-9]{1,8})*$")
DATA_ICON = re.compile(
    r"^data:(?:image/svg\+xml|image/png|image/jpeg|image/webp);base64,([A-Za-z0-9+/]*={0,2})$"
)
BASE64 = re.compile(r"^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$")
MAX_PUBLISH_TIMESTAMP = 10**11
RANGE_TEXT = re.compile(r"^[\d.*xX^~<>=| \-+]+$")
DECLARATION = {"title": {"en": "x"}}
SORT_KEY = {"title": {"en": "x"}, "order": "asc"}


class MarketIndexError(ValueError):
    """An index that violates format 1, with the JSON path and rule."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path} {reason}")
        self.path = path
        self.reason = reason


def fail(path: str, reason: str) -> Any:
    """Raise the format error."""
    raise MarketIndexError(path, reason)


def _object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        fail(path, "must be an object")
    return value  # type: ignore


def _string(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        fail(path, "must be a string with a non-whitespace character")
    return value  # type: ignore


def _optional(obj: dict[str, Any], key: str, path: str, read: Any) -> Any:
    return read(obj[key], f"{path}.{key}") if key in obj else None


def localized_text(value: Any, path: str) -> str | dict[str, str]:
    """Read localized text: a string, or an object with an ``en`` member."""
    if not isinstance(value, dict):
        return _string(value, path)
    obj = value
    text: dict[str, str] = {}
    for language, member in obj.items():
        if not LANGUAGE_ID.fullmatch(language):
            fail(f"{path}.{language}", "must be keyed by a lowercase language id")
        text[language] = _string(member, f"{path}.{language}")
    if "en" not in text:
        fail(path, "must contain en")
    return text


def http_url(value: Any, path: str, protocols: tuple[str, ...]) -> str:
    """Validate an absolute URL without credentials, query or fragment."""
    text = _string(value, path)
    try:
        parsed = urlparse(text)
    except ValueError:
        fail(path, "must be an absolute URL")
    if not parsed.scheme or not parsed.netloc:
        fail(path, "must be an absolute URL")
    if parsed.scheme not in protocols:
        fail(path, f"must use {' or '.join(protocols)}")
    if parsed.username or parsed.password:
        fail(path, "must not contain credentials")
    if parsed.query or parsed.fragment or "?" in text or "#" in text:
        fail(path, "must not contain a query or fragment")
    return text


def git_url(value: Any, path: str) -> str:
    """Validate a canonical https Git repository URL."""
    url = http_url(value, path, ("https",))
    if not re.fullmatch(r"(?:/[^/]+){2,}", urlparse(url).path):
        fail(path, "must name a repository with at least two path segments")
    if re.search(r"\.(?:tgz|tar\.gz)$", urlparse(url).path, re.IGNORECASE):
        fail(path, "must name a repository, not a tarball")
    return url


def package_path(value: Any, path: str) -> str:
    """Validate a relative directory of allowed segments."""
    text = _string(value, path)
    if any(
        part in (".", "..") or not PATH_SEGMENT.fullmatch(part)
        for part in text.split("/")
    ):
        fail(
            path,
            "must be a relative directory of letters, digits, and ._@+- segments without . or ..",
        )
    return text


def semver_key(version: str) -> tuple[int, int, int, int, tuple[Any, ...]]:
    """Return a descending-comparable key for one exact SemVer version."""
    match = SEMVER.fullmatch(version)
    if match is None:
        fail("version", "must be an exact SemVer version")
    core = version.split("+", 1)[0].split("-", 1)
    parts = [int(p) for p in core[0].split(".")]
    if "-" in version.split("+", 1)[0]:
        pre = core[1].split(".")
        prekey = tuple((0, int(p)) if p.isdigit() else (1, p) for p in pre)
        return (*parts, 0, prekey)  # type: ignore
    return (*parts, 1, ())  # type: ignore


def _source(value: Any, path: str) -> dict[str, Any]:  # type: ignore
    obj = _object(value, path)
    if obj.get("type") == "npm":
        registry = _optional(
            obj, "registry", path, lambda v, p: http_url(v, p, ("https", "http"))
        )
        return {
            "type": "npm",
            **({"registry": registry} if registry is not None else {}),
        }
    if obj.get("type") == "git":
        commit = _string(obj.get("commit"), f"{path}.commit")
        if not COMMIT.fullmatch(commit):
            fail(f"{path}.commit", "must be a lowercase 40-hex-digit commit SHA")
        directory = _optional(obj, "path", path, package_path)
        return {
            "type": "git",
            "url": git_url(obj.get("url"), f"{path}.url"),
            "commit": commit,
            **({"path": directory} if directory is not None else {}),
        }
    fail(f"{path}.type", 'must be "npm" or "git"')


def _version(value: Any, path: str) -> dict[str, Any]:
    obj = _object(value, path)
    version = _string(obj.get("version"), f"{path}.version")
    if not SEMVER.fullmatch(version):
        fail(f"{path}.version", "must be an exact SemVer version")
    published = obj.get("publishTimestamp")
    if (
        not isinstance(published, int)
        or isinstance(published, bool)
        or published < 0
        or published >= MAX_PUBLISH_TIMESTAMP
    ):
        fail(
            f"{path}.publishTimestamp",
            "must be an integer number of Unix seconds in [0, 10^11)",
        )
    result: dict[str, Any] = {
        "version": version,
        "publishTimestamp": published,
        "source": _source(obj.get("source"), f"{path}.source"),
    }
    if "engines" in obj:
        engines = _object(obj["engines"], f"{path}.engines")
        if "dsh" in engines:  # pragma: no cover
            dsh = _string(engines["dsh"], f"{path}.engines.dsh")
            if dsh.startswith("workspace:"):
                fail(f"{path}.engines.dsh", "must not be a workspace: range")
            if not RANGE_TEXT.fullmatch(dsh):
                fail(f"{path}.engines.dsh", "must be a SemVer range")
            result["engines"] = {"dsh": dsh}
    return result


def _versions(value: Any, path: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        fail(path, "must be a non-empty array")
    seen: set[str] = set()
    parsed = []
    for index, member in enumerate(value):
        at = f"{path}[{index}]"
        entry = _version(member, at)
        if entry["version"] in seen:
            fail(f"{at}.version", f"duplicates {entry['version']}")
        seen.add(entry["version"])
        parsed.append(entry)
    return sorted(parsed, key=lambda v: semver_key(v["version"]), reverse=True)


def _plugin(value: Any, path: str, base: str) -> dict[str, Any]:
    obj = _object(value, path)
    name = _string(obj.get("name"), f"{path}.name")
    if len(name) > PACKAGE_NAME_MAX_LENGTH or not PACKAGE_NAME.fullmatch(name):
        fail(f"{path}.name", "must be a valid npm package name")
    result: dict[str, Any] = {"name": name}
    for key in ("title", "description"):
        if key in obj:
            result[key] = localized_text(obj[key], f"{path}.{key}")
    if "icon" in obj:
        result["icon"] = _icon(obj["icon"], f"{path}.icon", base)
    for key in ("author",):
        if key in obj:
            result[key] = _string(obj[key], f"{path}.{key}")
    if "homepage" in obj:
        result["homepage"] = _string(obj["homepage"], f"{path}.homepage")
    if "repository" in obj:
        repo = _object(obj["repository"], f"{path}.repository")
        directory = _optional(repo, "directory", f"{path}.repository", package_path)
        result["repository"] = {
            "url": http_url(
                repo.get("url"), f"{path}.repository.url", ("https", "http")
            ),
            **({"directory": directory} if directory is not None else {}),
        }
    metadata = obj.get("metadata")
    meta: dict[str, Any] = {"keywords": [], "labels": [], "sortKeys": {}}
    if metadata is not None:
        mo = _object(metadata, f"{path}.metadata")
        if mo.get("keywords") is not None:
            keywords = mo["keywords"]
            if not isinstance(keywords, list):
                fail(f"{path}.metadata.keywords", "must be an array")
            meta["keywords"] = [
                _string(k, f"{path}.metadata.keywords[{i}]")
                for i, k in enumerate(keywords)
            ]
        if mo.get("sortKeys") is not None:  # pragma: no cover
            for key, sort_value in _object(
                mo["sortKeys"], f"{path}.metadata.sortKeys"
            ).items():
                if sort_value is not None and (
                    not isinstance(sort_value, (int, float))
                    or isinstance(sort_value, bool)
                ):
                    fail(f"{path}.metadata.sortKeys.{key}", "must be a finite number")
                if sort_value is not None:  # pragma: no cover
                    meta["sortKeys"][key] = sort_value
    result["metadata"] = meta
    result["versions"] = _versions(obj.get("versions"), f"{path}.versions")
    return result


def _icon(value: Any, path: str, base: str) -> str:
    text = _string(value, path)
    if text.startswith("data:"):
        match = DATA_ICON.fullmatch(text)
        if match is None or not match.group(1) or not BASE64.fullmatch(match.group(1)):
            fail(path, "must be a base64 SVG, PNG, JPEG, or WebP data URL")
        payload = match.group(1)  # type: ignore
        size = len(payload) // 4 * 3 - (
            2 if payload.endswith("==") else 1 if payload.endswith("=") else 0
        )
        if size > MAX_INLINE_ICON_BYTES:
            fail(
                path,
                f"must not exceed {MAX_INLINE_ICON_BYTES // 1024} KiB of decoded bytes",
            )
        return text
    resolved = urljoin(base, text)
    if (
        urlparse(resolved).scheme not in ("https",)
        and urlparse(resolved).netloc != urlparse(base).netloc
    ):
        fail(path, "must resolve to https or the index origin")
    return resolved


def parse_market_index(value: Any, index_url: str) -> dict[str, Any]:
    """Validate a parsed format-1 index and return its normalized form."""
    try:
        parsed_url = urlparse(index_url)
    except ValueError:
        fail("$", f"index URL {index_url!r} must be an absolute URL")
    if not parsed_url.scheme or not parsed_url.netloc:
        fail("$", f"index URL {index_url!r} must be an absolute URL")
    obj = _object(value, "$")
    if obj.get("format") != 1:
        fail("$.format", "must be 1")
    if not isinstance(obj.get("plugins"), list):
        fail("$.plugins", "must be an array")
    base = urljoin(index_url, "/")
    plugins: list[dict[str, Any]] = []
    names: set[str] = set()
    for position, entry in enumerate(obj["plugins"]):
        path = f"$.plugins[{position}]"
        parsed = _plugin(entry, path, base)
        if parsed["name"] in names:
            fail(f"{path}.name", f"duplicates {parsed['name']}")
        names.add(parsed["name"])
        plugins.append(parsed)
    metadata: dict[str, Any] = {"categories": {}, "labels": {}, "sortKeys": {}}
    if "metadata" in obj:
        raw = _object(obj["metadata"], "$.metadata")
        for group in ("categories", "labels"):
            for key, member_value in _object(
                raw.get(group, {}), f"$.metadata.{group}"
            ).items():
                if not key:
                    fail(f"$.metadata.{group}", "must not declare an empty id")
                declaration = _object(member_value, f"$.metadata.{group}.{key}")
                metadata[group][key] = {
                    "title": localized_text(
                        declaration.get("title"), f"$.metadata.{group}.{key}.title"
                    )
                }
        for key, member_value in _object(
            raw.get("sortKeys", {}), "$.metadata.sortKeys"
        ).items():
            declaration = _object(member_value, f"$.metadata.sortKeys.{key}")
            order = declaration.get("order")
            if order not in ("asc", "desc"):
                fail(f"$.metadata.sortKeys.{key}.order", 'must be "asc" or "desc"')
            metadata["sortKeys"][key] = {
                "title": localized_text(
                    declaration.get("title"), f"$.metadata.sortKeys.{key}.title"
                ),
                "order": order,
            }
    title = localized_text(obj.get("title"), "$.title")
    result: dict[str, Any] = {
        "format": 1,
        "title": title,
        "metadata": metadata,
        "plugins": plugins,
    }
    if "description" in obj:
        result["description"] = localized_text(obj["description"], "$.description")
    return result


__all__ = [
    "MAX_INLINE_ICON_BYTES",
    "MarketIndexError",
    "parse_market_index",
    "semver_key",
]
