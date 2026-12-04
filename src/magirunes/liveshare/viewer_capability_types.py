# ruff: noqa: E501
"""The shareable endpoint catalog and the owner's per-plugin policies.

Ports ``packages/experimental/liveshare/src/host/viewer-capability-types.ts``.
The wire types live in ``share-api-types``; this module gives the Host its names for them.
"""

from __future__ import annotations

from typing import TypedDict


class ViewerPluginPolicy(TypedDict):
    """One share's exposure for one plugin: all of its offered methods, none, or an explicit subset."""

    plugin: str
    mode: str  # 'all' | 'none' | 'custom'
    endpoints: list[str] | None


__all__ = ["ViewerPluginPolicy"]
