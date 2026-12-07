# ruff: noqa: E501
"""The tool surface a shared Session and its fork children may use.

Ports ``packages/experimental/liveshare/src/host/shared-tools.ts``.

The source-session sandbox and each fork child's limit read this one table, so both admit the
same tools at the same tiers. Each entry states how that tool's arguments name workspace paths
and how a checked call is handed back with canonical paths; a tool the table does not name is
refused.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypedDict

from magirunes.experimental.liveshare.wire_json import is_record

RUN_CODE_NAME = "run_code"

# Tier that admits one shared tool.
SharedToolTier = str  # 'view' | 'write'


class SharedToolPaths(TypedDict):
    """Paths one tool call names, as an enforcement guard reads them."""

    paths: list[str] | None
    no_file_effect: bool


class SharedToolCall(TypedDict):
    """One confined call's validated arguments."""

    paths: list[str]
    rewrite: Callable[[list[str]], dict[str, Any]]


class SharedEditArguments(TypedDict):
    """One confined edit call's validated arguments."""

    file_path: str
    old_string: str
    new_string: str
    replace_all: bool


# Every tool the shared surface admits, in the order replacements are installed.
SHARED_TOOL_PROFILES: list[dict[str, Any]] = [
    {
        "name": "read",
        "tier": "view",
        "no_file_effect": False,
        "defaults_to_workspace": False,
    },
    {
        "name": "read_image",
        "tier": "view",
        "no_file_effect": False,
        "defaults_to_workspace": False,
    },
    {
        "name": "glob",
        "tier": "view",
        "no_file_effect": False,
        "defaults_to_workspace": True,
    },
    {
        "name": "grep",
        "tier": "view",
        "no_file_effect": False,
        "defaults_to_workspace": True,
    },
    {
        "name": "present",
        "tier": "view",
        "no_file_effect": False,
        "defaults_to_workspace": False,
    },
    {
        "name": "todo_write",
        "tier": "view",
        "no_file_effect": True,
        "defaults_to_workspace": False,
    },
    {
        "name": "skill",
        "tier": "view",
        "no_file_effect": True,
        "defaults_to_workspace": False,
    },
    {
        "name": "web_search",
        "tier": "view",
        "no_file_effect": True,
        "defaults_to_workspace": False,
    },
    {
        "name": "web_fetch",
        "tier": "view",
        "no_file_effect": True,
        "defaults_to_workspace": False,
    },
    # The PTC transport declares no path of its own: the program runs under the owner's standing file
    # policy, and every nested call is a separate execution this same guard and replacement set judge.
    {
        "name": RUN_CODE_NAME,
        "tier": "view",
        "no_file_effect": True,
        "defaults_to_workspace": False,
    },
    {
        "name": "edit",
        "tier": "write",
        "no_file_effect": False,
        "defaults_to_workspace": False,
    },
    {
        "name": "write",
        "tier": "write",
        "no_file_effect": False,
        "defaults_to_workspace": False,
    },
]


def shared_tool_profile(name: str) -> dict[str, Any] | None:
    """Look up one tool on the shared surface."""
    for profile in SHARED_TOOL_PROFILES:
        if profile["name"] == name:
            return profile
    return None


def shared_tool_names(tier: SharedToolTier) -> list[str]:
    """List the names the shared surface admits at one tier."""
    return [
        profile["name"]
        for profile in SHARED_TOOL_PROFILES
        if profile["tier"] == "view" or tier == "write"
    ]


def describe_shared_tool(name: str, args: Any) -> SharedToolPaths:
    """Describe one call for an enforcement guard."""
    profile = shared_tool_profile(name)
    if profile is None:
        return {"paths": None, "no_file_effect": False}
    if profile.get("no_file_effect"):
        return {"paths": [], "no_file_effect": True}
    call = shared_tool_call(profile, args)
    return (
        {"paths": call["paths"], "no_file_effect": False}
        if call is not None
        else {"paths": None, "no_file_effect": False}
    )


def shared_tool_call(profile: dict[str, Any], args: Any) -> SharedToolCall | None:
    """Read one call's arguments."""
    if not is_record(args):
        return None
    name = profile["name"]
    if name == "read":
        return file_path_call(args)
    if name == "read_image":
        return file_path_call(args)
    if name == "glob":
        return search_path_call(args)
    if name == "grep":
        return search_path_call(args)
    if name == "present":
        return presented_files_call(args)
    if name in ("edit", "write"):
        return file_path_call(args)
    return no_file_call(args)


def file_path_call(args: dict[str, Any]) -> SharedToolCall | None:
    """Read one call whose only path argument is `file_path`."""
    path = args.get("file_path")
    if not isinstance(path, str) or path == "":
        return None
    return {
        "paths": [path],
        "rewrite": lambda canonical: {**args, "file_path": canonical[0]},
    }


def search_path_call(args: dict[str, Any]) -> SharedToolCall | None:
    """Read a search call whose optional `path` argument selects its root."""
    path = args.get("path")
    if path is None:
        return {
            "paths": [],
            "rewrite": lambda canonical: {**args, "path": canonical[0]},
        }
    if not isinstance(path, str) or path == "":
        return None
    return {
        "paths": [path],
        "rewrite": lambda canonical: {**args, "path": canonical[0]},
    }


def presented_files_call(args: dict[str, Any]) -> SharedToolCall | None:
    """Read a delivery call whose `files` entries each name a path."""
    files = args.get("files")
    if not isinstance(files, list):
        return None
    entries: list[dict[str, Any]] = []
    paths: list[str] = []
    for file_entry in files:
        if not isinstance(file_entry, dict):
            return None
        path = file_entry.get("path")
        if not isinstance(path, str) or path == "":
            return None
        entries.append(file_entry)
        paths.append(path)
    return {
        "paths": paths,
        "rewrite": lambda canonical: {
            **args,
            "files": [
                {**file_entry, "path": canonical[i]}
                for i, file_entry in enumerate(entries)
            ],
        },
    }


def no_file_call(args: dict[str, Any]) -> SharedToolCall:
    """Read a call the tool declares has no filesystem effect."""
    return {"paths": [], "rewrite": lambda canonical: args}


__all__ = [
    "RUN_CODE_NAME",
    "SHARED_TOOL_PROFILES",
    "SharedEditArguments",
    "SharedToolCall",
    "SharedToolPaths",
    "describe_shared_tool",
    "file_path_call",
    "no_file_call",
    "presented_files_call",
    "search_path_call",
    "shared_tool_call",
    "shared_tool_names",
    "shared_tool_profile",
]
