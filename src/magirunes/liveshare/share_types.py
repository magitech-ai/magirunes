"""Readers for share access, plugin offers and endpoint policies.

Ports ``packages/experimental/liveshare/src/client/share-types.ts``. Only a
complete, well-typed record becomes presentable; malformed entries are dropped.
"""

from __future__ import annotations

from typing import Any


def read_access(value: Any) -> dict[str, Any] | None:
    """Summarize a confirmed share ACL, or None for a legacy/malformed record."""
    if not isinstance(value, dict):
        return None
    if value.get("mode") not in ("open", "selected"):
        return None
    selected, deployment = (
        value.get("selected"),
        value.get("deploymentAllowedSubjectIds"),
    )
    if not isinstance(selected, list) or not isinstance(deployment, list):
        return None
    return {
        "mode": value["mode"],
        "selectedCount": len(selected),
        "deploymentCount": len(deployment),
    }


def read_plugin_access(value: Any) -> str:
    """Only an explicit `all` opens plugin methods; everything else reads none."""
    return value if value in ("all", "custom") else "none"


def _endpoint_list(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    if not all(isinstance(item, str) for item in value):
        return None
    return list(value)


def _texts(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    return {key: item for key, item in value.items() if isinstance(item, str) and item}


def read_offered_plugins(value: Any) -> list[dict[str, Any]]:
    """Read the host-reported plugin catalog, dropping unreadable entries."""
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        plugin = entry.get("plugin")
        if not isinstance(plugin, str) or not plugin:
            continue
        endpoints = _endpoint_list(entry.get("endpoints"))
        if endpoints is None:
            continue
        item: dict[str, Any] = {"plugin": plugin}
        package = entry.get("package")
        if isinstance(package, str) and package:
            item["package"] = package
        titles = _texts(entry.get("titles"))
        if titles:
            item["titles"] = titles
        item["endpoints"] = endpoints
        descriptions = _texts(entry.get("descriptions"))
        if descriptions:
            item["descriptions"] = descriptions
        result.append(item)
    return result


def read_viewer_policies(value: Any) -> list[dict[str, Any]]:
    """Read stored per-plugin endpoint policies, dropping malformed groups."""
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        plugin, mode = entry.get("plugin"), entry.get("mode")
        if (
            not isinstance(plugin, str)
            or not plugin
            or mode not in ("all", "none", "selected")
        ):
            continue
        endpoints: list[str] | None = None
        if "endpoints" in entry:
            endpoints = _endpoint_list(entry["endpoints"])
            if endpoints is None:
                continue
        item: dict[str, Any] = {"plugin": plugin, "mode": mode}
        if endpoints is not None:
            item["endpoints"] = endpoints
        result.append(item)
    return result


__all__ = [
    "read_access",
    "read_offered_plugins",
    "read_plugin_access",
    "read_viewer_policies",
]
