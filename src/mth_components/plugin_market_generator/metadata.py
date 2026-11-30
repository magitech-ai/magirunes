# ruff: noqa: E501, PLR0912
"""Read a package's display metadata without evaluating its code.

Ports ``apps/plugin-market-generator/src/metadata.ts``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from mth_components.plugin_market_generator.files import PackageFiles, resolve_path

GENERATED_ICON = re.compile(r"^[0-9a-f]{16}\.(?:svg|png|jpg|jpeg|webp)$")
LANGUAGE_ID = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")
MAX_ICON_BYTES = 256 * 1024
ICON_TYPES = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
PATH_SEGMENT = re.compile(r"^[A-Za-z0-9._@+-]+$")


@dataclass(frozen=True)
class IconFile:
    """An icon too large to inline, written by the caller."""

    path: str
    bytes: bytes


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _resource(manifest: dict[str, Any], subpath: str) -> str | None:
    exports = manifest.get("exports")
    if exports is None:
        return resolve_path("", subpath)
    key = "." + subpath[1:]
    targets = exports.get(key) if isinstance(exports, dict) else None
    if targets is None:
        return None

    def resolve_target(target: Any) -> str | None:
        if isinstance(target, str):
            return resolve_path("", target)
        if isinstance(target, list):
            for item in target:
                resolved = resolve_target(item)
                if resolved is not None:
                    return resolved
            return None
        if isinstance(target, dict):  # pragma: no cover
            for condition in ("import", "node", "default"):
                if condition in target:
                    resolved = resolve_target(target[condition])
                    if resolved is not None:  # pragma: no cover
                        return resolved
        return None

    return resolve_target(targets)


def _locale_fields(raw: bytes) -> dict[str, str] | str:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        return f"{type(error).__name__}: {error}"
    if not isinstance(parsed, dict):
        return "must be a JSON object"
    meta = parsed.get("meta")
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        return "meta must be an object"
    fields: dict[str, str] = {}
    for key in ("title", "description"):
        if key in meta:
            value = meta[key]
            if _text(value) is None:
                return f"meta.{key} must be a non-empty string"
            fields[key] = value
    return fields


async def _dictionaries(
    files: PackageFiles, manifest: dict[str, Any], warn: Any
) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    english = _resource(manifest, "./locale/en.json")
    if english is None or files.file(english) is None:
        return result
    directory = english.rsplit("/", 1)[0] if "/" in english else "."
    listed = "" if directory == "." else directory
    for name in files.file_names(listed):
        if not name.endswith(".json"):
            continue
        language = name[:-5]
        path = _resource(manifest, f"./locale/{name}")
        parent = path.rsplit("/", 1)[0] if path and "/" in path else "."
        raw = (
            await files.read(path) if path is not None and parent == directory else None
        )
        if not LANGUAGE_ID.fullmatch(language):
            problem = "its name is not a language id"
        elif language.lower() in result:
            problem = f"duplicates locale {language.lower()}"
        elif raw is None:
            problem = f"./locale/{name} does not resolve into {directory}"
        else:
            fields = _locale_fields(raw)
            if isinstance(fields, str):
                problem = fields
            else:
                result[language.lower()] = fields
                continue
        warn(f"locale file {f'{listed}/{name}'.lstrip('/')} ignored: {problem}")
    return result


def _localized(
    field: str, locales: dict[str, dict[str, str]], fallback: str | None
) -> str | dict[str, str] | None:
    translated = [
        (language, fields[field])
        for language, fields in locales.items()
        if field in fields
    ]
    if not translated:
        return fallback
    english = locales.get("en", {}).get(field, fallback)
    if english is None:
        return None
    if len(translated) == 1 and translated[0][0] == "en":
        return english
    return {
        "en": english,
        **{language: value for language, value in translated if language != "en"},
    }


def _repository_url(declared: str) -> str | None:
    text = declared.strip()
    shorthand = text.split("#", 1)[0]
    match = re.fullmatch(
        r"(?:(github|gitlab|bitbucket):)?([^/\s]+)/([^/\s]+)", shorthand
    )
    if match:
        host = {"gitlab": "gitlab.com", "bitbucket": "bitbucket.org"}.get(
            match.group(1) or "", "github.com"
        )
        return f"https://{host}/{match.group(2)}/{match.group(3)}"
    plain = shorthand[4:] if shorthand.startswith("git+") else shorthand
    try:
        parsed = urlparse(plain)
    except ValueError:
        return None
    if parsed.scheme in ("ssh", "git+ssh") and parsed.netloc.endswith("github.com"):
        return f"https://github.com{re.sub(r'\.git$', '', parsed.path)}"
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        return None
    host = parsed.netloc.rsplit("@", 1)[-1]
    path = re.sub(r"\.git$", "", parsed.path)
    return f"{parsed.scheme}://{host}{path}"


def _repository(value: Any, warn: Any) -> dict[str, str] | None:
    if value is None:
        return None
    obj = value if isinstance(value, dict) else {}
    declared = _text(obj.get("url") if isinstance(value, dict) else value)
    url = _repository_url(declared) if declared else None
    if url is None:
        warn(
            f"package.json repository {json.dumps(value)} names no http(s) repository page; it is omitted"
        )
        return None
    directory = _text(obj.get("directory"))
    if directory is not None:
        directory = re.sub(r"^\./|\/$", "", directory)
    valid = directory is not None and all(
        part not in (".", "..") and PATH_SEGMENT.fullmatch(part)
        for part in directory.split("/")
    )
    if obj.get("directory") is not None and not valid:
        warn(
            f"package.json repository.directory {json.dumps(obj['directory'])} is not a relative directory; it is omitted"
        )
    return {"url": url, **({"directory": directory} if valid else {})}  # type: ignore


async def _icon(
    files: PackageFiles, manifest: dict[str, Any]
) -> dict[str, Any] | str | None:
    path: str | None
    if manifest.get("icon") is None:
        path = _resource(manifest, "./icon")
        if path is None or files.file(path) is None:
            return None
    else:
        declared = _text(manifest["icon"])
        if declared is None or re.match(r"^[A-Za-z][A-Za-z\d+.-]*:", declared):
            return "icon must be a relative file path"
        path = resolve_path("", declared)
        if path is None:
            return f"icon {declared} is outside the package"
    extension = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    content_type = ICON_TYPES.get(f".{extension}")
    if content_type is None:
        return f"icon {path} must be SVG, PNG, JPEG, or WebP"
    entry = files.file(path)
    if entry is None:
        return f"icon {path} is not a file in the package"
    if entry.size > MAX_ICON_BYTES:
        return f"icon {path} exceeds 256 KiB"
    return {"type": content_type, "path": path, "bytes": entry.read()}


async def read_display_metadata(
    files: PackageFiles,
    manifest: dict[str, Any],
    *,
    inline_bytes: int,
    warn: Any,
) -> dict[str, Any]:
    """Read title, description, author, homepage, repository, keywords and icon."""
    locales = await _dictionaries(files, manifest, warn)
    title = _localized("title", locales, _text(manifest.get("name")))
    description = _localized("description", locales, _text(manifest.get("description")))
    author_value = manifest.get("author")
    person = (
        author_value.get("name") if isinstance(author_value, dict) else author_value
    )
    if isinstance(person, str):
        person = re.sub(r"<[^>]*>|\([^)]*\)", "", person).strip()
    author = _text(person)
    homepage = _text(manifest.get("homepage"))
    linkable = False
    if homepage is not None:
        try:
            parsed = urlparse(homepage)
            linkable = bool(
                parsed.scheme and parsed.netloc and parsed.scheme in ("https", "http")
            )
        except ValueError:
            linkable = False
        if not linkable:
            warn(
                f"package.json homepage {json.dumps(homepage)} is not an http(s) URL; it is omitted"
            )
    repository = _repository(manifest.get("repository"), warn)
    keywords = manifest.get("keywords")
    valid_keywords = (
        keywords
        if isinstance(keywords, list) and all(isinstance(k, str) for k in keywords)
        else None
    )
    if "keywords" in manifest and valid_keywords is None:
        warn("package.json keywords must be an array of strings; it is omitted")
    display: dict[str, Any] = {}
    if title is not None:  # pragma: no cover
        display["title"] = title
    if description is not None:
        display["description"] = description
    if author is not None:
        display["author"] = author
    if linkable:
        display["homepage"] = homepage
    if repository is not None:
        display["repository"] = repository
    if valid_keywords is not None:
        display["metadata"] = {"keywords": valid_keywords}
    icon = await _icon(files, manifest)
    result: dict[str, Any] = {"display": display}
    if isinstance(icon, str):
        warn(f"{icon}; the icon is omitted")
    if isinstance(icon, dict):
        data = icon["bytes"]
        if len(data) <= inline_bytes:
            display["icon"] = (
                f"data:{icon['type']};base64,{base64.b64encode(data).decode('ascii')}"
            )
        else:
            digest = hashlib.sha256(data).hexdigest()[:16]
            path = f"icons/{digest}.{extension_of(icon['path'])}"
            display["icon"] = path
            result["iconFile"] = IconFile(path, data)
    return result


def extension_of(path: str) -> str:
    """Return the lowercase extension of one path."""
    return path.rsplit(".", 1)[-1].lower() if "." in path else ""


__all__ = ["GENERATED_ICON", "IconFile", "read_display_metadata"]
