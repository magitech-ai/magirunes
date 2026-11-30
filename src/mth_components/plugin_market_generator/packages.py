# ruff: noqa: E501, PLR0912, RUF059, SIM102
"""Package manifest reading and bundle discovery.

Ports ``apps/plugin-market-generator/src/packages.ts`` from the pinned reference.
"""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any

import yaml  # type: ignore

from mth_components.plugin_market_generator.files import PackageFiles

SCAN_DEPTH = 3
SKIPPED_DIRECTORIES = {
    "node_modules",
    "test",
    "tests",
    "fixtures",
    "examples",
    "example",
}
DSH_PEER = re.compile(r"^@deepseek-ai/dsh(?:-|$)")
CURRENT_DSH = {"workspace:*", "workspace:^", "workspace:~"}
MAX_RANGE_ALTERNATIVES = 256
VERSION = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
X_RANGE = re.compile(r"^\^?v?\d+(?:\.\d+)?\.(?:x|X|\*)$")
RANGE_CHARS = re.compile(r"^[\d.*xX^~<>=| \-+\.A-Za-z]+$")


class DshRangeError(Exception):
    """An installation-rejected DSH range, returned like the reference's Error value."""


def _is_object(value: Any) -> bool:
    return isinstance(value, dict)


async def read_manifest(files: PackageFiles, directory: str) -> dict[str, Any] | None:
    """Read one package.json, returning None when absent or malformed."""
    path = f"{directory}/package.json" if directory else "package.json"
    raw = await files.read(path)
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return value if _is_object(value) else None


def is_bundle(manifest: dict[str, Any] | None) -> bool:
    """Whether a manifest declares a DSH bundle patch."""
    dsh = manifest.get("dsh") if manifest else None
    bundle = dsh.get("bundle") if _is_object(dsh) else None  # type: ignore
    if not _is_object(bundle):
        return False
    patch = bundle.get("patch")  # type: ignore
    return isinstance(patch, str) or (
        isinstance(patch, list) and all(isinstance(p, str) for p in patch)
    )


def is_private(manifest: dict[str, Any] | None) -> bool:
    """Whether a manifest sets private to the boolean true."""
    return bool(manifest and manifest.get("private") is True)


def _parse(version: str) -> tuple[int, int, int, str] | None:
    text = version.strip().lstrip("v").split("+", 1)[0]
    core = text.split("-", 1)
    parts = core[0].split(".")
    if not parts or len(parts) > 3 or any(not part.isdigit() for part in parts):
        return None
    numbers = [int(part) for part in parts]
    while len(numbers) < 3:
        numbers.append(0)
    return numbers[0], numbers[1], numbers[2], core[1] if len(core) > 1 else ""


def _bump(parts: tuple[int, int, int, str], where: str) -> str:
    major, minor, patch, _ = parts
    if where == "major":
        return f"{major + 1}.0.0-0"
    if where == "minor":
        return f"{major}.{minor + 1}.0-0"
    return f"{major}.{minor}.{patch + 1}-0"


def _normalize_alternative(alternative: str) -> tuple[list[str], bool]:
    """Turn one npm range alternative into comparator values and a wildcard flag."""
    text = alternative.strip()
    if text in ("", "*", "x", "X"):
        return [], True
    if " - " in text:
        lower, upper = (part.strip() for part in text.split(" - ", 1))
        low = _parse(lower)
        high = _parse(upper)
        if low is None or high is None:
            return [], True
        return [
            f">={lower}-{'' if low[3] else '0'}" if not low[3] else f">={lower}",
            f"<{_bump(high, 'patch')}",
        ], False
    values: list[str] = []
    for token in text.split():
        xrange = re.fullmatch(r"\^?v?(\d+)(?:\.(\d+))?\.(?:x|X|\*)", token)
        if xrange:
            major = int(xrange.group(1))
            minor = int(xrange.group(2)) if xrange.group(2) else None
            lower = f"{major}.{minor}.0-0" if minor is not None else f"{major}.0.0-0"
            upper = (
                f"{major}.{minor + 1}.0-0"
                if minor is not None
                else f"{major + 1}.0.0-0"
            )
            return [f">={lower}", f"<{upper}"], False
        if token in ("*", "x", "X"):
            return [], True  # pragma: no cover
        if token.startswith("^"):
            parts = _parse(token[1:])
            if parts is None:
                return [], True
            major, minor, patch, _ = parts
            where = "major" if major > 0 else "minor" if minor > 0 else "patch"
            values.extend([f">={token[1:]}", f"<{_bump(parts, where)}"])
        elif token.startswith("~"):
            parts = _parse(token[1:])
            if parts is None:
                return [], True
            values.extend([f">={token[1:]}", f"<{_bump(parts, 'minor')}"])
        elif token.startswith("<="):
            parts = _parse(token[2:])
            if parts is None:
                return [], True
            values.append(f"<{_bump(parts, 'patch')}")
        elif token.startswith((">=", ">", "<", "=")):
            parts = _parse(token.lstrip("><="))
            if parts is None:
                return [], True
            values.append(token)
        else:
            parts = _parse(token)
            values.append(f">={token}" if parts is not None else token)
    return values, False


def _comparator(comparator: str) -> tuple[str, tuple[int, int, int, str]] | None:
    op = ">="
    text = comparator
    for candidate in (">=", "<=", ">", "<", "="):
        if comparator.startswith(candidate):
            op, text = candidate, comparator[len(candidate) :]
            break
    parts = _parse(text)
    if parts is None:
        return None
    return op, parts


def _satisfiable(comparators: list[str]) -> bool:
    lower: tuple[int, int, int, str] | None = None
    upper: tuple[int, int, int, str] | None = None
    for comparator in comparators:
        parsed = _comparator(comparator)
        if parsed is None:
            return False
        op, parts = parsed
        if op in (">=", ">"):
            if lower is None or parts[:3] > lower[:3]:
                lower = parts
        elif op in ("<=", "<"):  # pragma: no cover
            if upper is None or parts[:3] < upper[:3]:
                upper = parts
    if lower is not None and upper is not None:
        if lower[:3] > upper[:3]:
            return False
        if lower[:3] == upper[:3]:
            return False
    return True


def _valid_range(range_text: str) -> bool:
    return (
        bool(range_text)
        and not range_text.startswith("workspace:")
        and bool(RANGE_CHARS.fullmatch(range_text))
    )


def dsh_range(manifest: dict[str, Any]) -> str | DshRangeError | None:
    """The engines.dsh range, or the conjunction of DSH peer ranges."""
    engines = manifest.get("engines")
    declared = engines.get("dsh") if _is_object(engines) else None  # type: ignore
    ranges = [declared] if isinstance(declared, str) else []
    if not ranges:
        peers = manifest.get("peerDependencies")
        if _is_object(peers):
            ranges = [
                range_text
                for name, range_text in peers.items()  # type: ignore
                if DSH_PEER.match(name)
                and isinstance(range_text, str)
                and range_text not in CURRENT_DSH
            ]
    used = list(dict.fromkeys(range_text.strip() for range_text in ranges))
    used = [range_text for range_text in used if range_text not in ("*", ">=0")]
    if not used:
        return None
    for range_text in used:
        if not _valid_range(range_text):
            return DshRangeError(
                f"DSH range {json.dumps(range_text)} is not a valid SemVer range"
            )
    combinations: list[list[str]] = [[]]
    for range_text in used:
        alternatives: list[list[str]] = []
        unconstrained = False
        for alternative in range_text.split("||"):
            if not alternative.strip():
                unconstrained = True
            values, _ = _normalize_alternative(alternative)
            alternatives.append(values)
        if unconstrained:
            continue
        if len(combinations) * len(alternatives) > MAX_RANGE_ALTERNATIVES:
            return DshRangeError(
                f"DSH peer ranges combine into more than {MAX_RANGE_ALTERNATIVES} alternatives"
            )
        combinations = [
            list(dict.fromkeys(prefix + alternative))
            for prefix in combinations
            for alternative in alternatives
        ]
        combinations = [
            combination for combination in combinations if _satisfiable(combination)
        ]
    if not combinations:
        count = "the DSH range" if len(used) == 1 else "every DSH peer range"
        return DshRangeError(f"no DSH version satisfies {count}: {', '.join(used)}")
    written = list(
        dict.fromkeys(" ".join(combination) or "*" for combination in combinations)
    )
    if "*" in written:
        return None
    return used[0] if len(used) == 1 else " || ".join(written)


def _strings(value: Any) -> list[str]:
    return (
        [item for item in value if isinstance(item, str)]
        if isinstance(value, list)
        else []
    )


async def _workspace_globs(
    files: PackageFiles, manifest: dict[str, Any] | None
) -> list[str]:
    declared = manifest.get("workspaces") if manifest else None
    from_manifest = (
        _strings(declared)
        if isinstance(declared, list)
        else _strings(declared.get("packages"))  # type: ignore
        if _is_object(declared)
        else []
    )
    raw = await files.read("pnpm-workspace.yaml")
    parsed: Any = None
    if raw is not None:
        try:
            parsed = yaml.safe_load(raw.decode("utf-8"))
        except yaml.YAMLError:
            parsed = None
    from_pnpm = _strings(parsed.get("packages")) if _is_object(parsed) else []
    return [glob for glob in (*from_manifest, *from_pnpm) if not glob.startswith("!")]


def _directories(files: PackageFiles, directory: str) -> list[str]:
    return [
        name
        for name in files.directories(directory)
        if not name.startswith(".") and name != "node_modules"
    ]


def _segment_matches(pattern: str, name: str) -> bool:
    expression = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.fullmatch(expression, name) is not None


def _expand_glob(files: PackageFiles, glob: str) -> list[str]:
    segments = [
        part
        for part in str(PurePosixPath(glob.replace("./", "").rstrip("/"))).split("/")
        if part and part != "."
    ]
    if ".." in segments:
        return []  # pragma: no cover
    found: set[str] = set()

    def walk(relative: str, rest: list[str], depth: int) -> None:
        if not rest:
            found.add(relative)
            return
        head, tail = rest[0], rest[1:]
        if head == "**":
            walk(relative, tail, depth)
            if depth < SCAN_DEPTH:
                for name in _directories(files, relative):
                    walk(f"{relative}/{name}".lstrip("/"), rest, depth + 1)
            return
        for name in _directories(files, relative):
            if _segment_matches(head, name):
                walk(f"{relative}/{name}".lstrip("/"), tail, depth + 1)

    walk("", segments, 0)
    return sorted(found)


async def _scan(files: PackageFiles) -> list[str]:
    found: list[str] = []

    async def walk(relative: str, depth: int) -> None:
        for name in _directories(files, relative):
            if name in SKIPPED_DIRECTORIES:
                continue
            child = f"{relative}/{name}".lstrip("/")
            if is_bundle(await read_manifest(files, child)):
                found.append(child)
            elif depth < SCAN_DEPTH:
                await walk(child, depth + 1)

    await walk("", 1)
    return found


async def find_bundle_packages(files: PackageFiles, warn: Any = None) -> list[str]:
    """Locate bundle package directories in repository order."""
    warn = warn or (lambda message: None)
    manifest = await read_manifest(files, "")
    if is_bundle(manifest):
        return [""]
    declared: set[str] = set()
    for glob in await _workspace_globs(files, manifest):
        matches = _expand_glob(files, glob)
        if not matches:
            warn(f"workspace glob {json.dumps(glob)} matches no directory")
        for directory in matches:
            if is_bundle(await read_manifest(files, directory)):
                declared.add(directory)
    return sorted(declared or await _scan(files))


__all__ = [
    "CURRENT_DSH",
    "DSH_PEER",
    "DshRangeError",
    "dsh_range",
    "find_bundle_packages",
    "is_bundle",
    "is_private",
    "read_manifest",
]
