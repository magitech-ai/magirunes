# ruff: noqa: PTH103, PTH105, PTH110, PTH120, PTH123, SIM115
"""Atomic file writes and the read-only package file tree.

Ports ``apps/plugin-market-generator/src/files.ts`` from the pinned reference.
"""

from __future__ import annotations

import json
import os
import posixpath
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

MAX_TEXT_FILE_BYTES = 1024 * 1024


def write_if_changed(file: str, contents: bytes | str) -> bool:
    """Write through a temporary sibling, leaving an unchanged file alone."""
    data = contents.encode("utf-8") if isinstance(contents, str) else contents
    path = os.fspath(file)
    if os.path.exists(path) and open(path, "rb").read() == data:
        return False
    directory = os.path.dirname(path)
    if directory:  # pragma: no cover
        os.makedirs(directory, exist_ok=True)
    temporary = f"{path}.tmp-{os.getpid()}"
    with open(temporary, "wb") as handle:
        handle.write(data)
    os.replace(temporary, path)
    return True


def read_json_file(file: str) -> Any:
    """Read a JSON file, treating absence or malformed content as absent."""
    if not os.path.exists(file):
        return None
    try:
        with open(file, encoding="utf-8") as handle:
            return json.load(handle)
    except (ValueError, UnicodeDecodeError):
        return None


@dataclass(frozen=True)
class FileEntry:
    """One regular file of a package tree."""

    size: int
    read: Callable[[], bytes]


def resolve_path(base: str, reference: str) -> str | None:
    """Resolve a relative reference inside a tree, or None when it escapes."""
    if reference.startswith("/"):
        return None
    combined = posixpath.normpath(posixpath.join(base, reference))
    if combined == ".." or combined.startswith("../"):
        return None
    return "" if combined == "." else combined


class PackageFiles:
    """Regular files of an npm tarball or Git tree, read without a filesystem."""

    def __init__(self, files: dict[str, FileEntry]) -> None:
        self._files = files
        self._children: dict[str, dict[str, set[str] | list[str]]] = {}
        for path in files:
            segments = path.split("/")
            for depth, name in enumerate(segments):
                directory = "/".join(segments[:depth])
                children = self._children.setdefault(
                    directory, {"directories": set(), "files": []}
                )
                if depth == len(segments) - 1:
                    children["files"].append(name)  # type: ignore[union-attr]
                else:
                    children["directories"].add(name)  # type: ignore[union-attr]

    @staticmethod
    def resolve(base: str, reference: str) -> str | None:
        """Resolve a relative reference against a directory."""
        return resolve_path(base, reference)

    def file(self, path: str) -> FileEntry | None:
        """Return the file at one path, or None."""
        return self._files.get(path)

    async def read(self, path: str) -> bytes | None:
        """Read one text file, rejecting oversized values."""
        entry = self._files.get(path)
        if entry is None:
            return None
        if entry.size > MAX_TEXT_FILE_BYTES:
            raise ValueError(f"{path} exceeds {MAX_TEXT_FILE_BYTES} bytes")
        return entry.read()

    def directories(self, directory: str) -> list[str]:
        """Names of directories directly inside one directory, sorted."""
        return sorted(self._children.get(directory, {}).get("directories", set()))  # type: ignore[arg-type,return-value]

    def file_names(self, directory: str) -> list[str]:
        """Names of regular files directly inside one directory, sorted."""
        return sorted(self._children.get(directory, {}).get("files", []))  # type: ignore[arg-type,return-value]

    def within(self, directory: str) -> PackageFiles:
        """Return the subtree rooted at one directory."""
        if directory == "":
            return self
        prefix = f"{directory}/"
        return PackageFiles(
            {
                path[len(prefix) :]: entry
                for path, entry in self._files.items()
                if path.startswith(prefix)
            }
        )


def tree(contents: dict[str, str | bytes]) -> PackageFiles:
    """Build a PackageFiles tree from relative path to contents."""
    entries: dict[str, FileEntry] = {}
    for path, value in contents.items():
        data = value.encode("utf-8") if isinstance(value, str) else value
        entries[path] = FileEntry(len(data), lambda data=data: data)  # type: ignore
    return PackageFiles(entries)


__all__ = [
    "MAX_TEXT_FILE_BYTES",
    "FileEntry",
    "PackageFiles",
    "read_json_file",
    "resolve_path",
    "tree",
    "write_if_changed",
]
