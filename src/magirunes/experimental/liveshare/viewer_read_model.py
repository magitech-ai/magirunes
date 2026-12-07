"""Viewer read model: one share's context answer projected into page state.

Ports the pure projection at the heart of
``packages/experimental/liveshare/src/client/viewer-context.ts`` and
``viewer-capabilities.ts``, without the browser fetch or snapshot store.

A viewer page reads one ``/context`` answer and renders from a single normalized
state: the tier the owner granted, the code behind it, whether the read confirmed
anything, the fork switch, and the display facts the Relay reported. The model is
fail-closed: an answer it cannot read leaves the page at ``view`` and unconfirmed,
never raising the tier above what was granted.
"""

from __future__ import annotations

from typing import Any

from magirunes.experimental.liveshare.viewer_capabilities import (
    read_viewer_capabilities,
)


def _text(source: Any, key: str) -> str | None:
    """Read one non-empty string field from a decoded object."""
    if not isinstance(source, dict):
        return None
    value = source.get(key)
    return value if isinstance(value, str) and value else None


def _record(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def read_viewer_state(
    context: Any, share: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Project one context answer (and optional share facts) into page state.

    @param context - Decoded ``/context`` body, or None when unreadable.
    @param share - Public share facts from ``public_share_of``, when known.
    @returns A render-ready state; the tier never exceeds what was granted.
    """
    capabilities = read_viewer_capabilities(context)
    answer = _record(context)
    raw_capabilities = _record(answer.get("capabilities")) if answer else None
    fork = _record((raw_capabilities or {}).get("fork"))
    viewer = _record(answer.get("viewer")) if answer else None

    state: dict[str, Any] = {
        "mode": capabilities["mode"],
        "unconfirmed": bool(capabilities.get("unconfirmed")),
        "forkAllowed": bool(fork.get("allowed")) if fork else False,
    }
    reason = capabilities.get("reason")
    if reason:
        state["reason"] = reason

    owner = _text(answer, "ownerDisplayName") or _text(
        raw_capabilities, "ownerDisplayName"
    )
    if owner:
        state["owner"] = owner
    owner_subject = _text(answer, "ownerSubjectId")
    if owner_subject:
        state["ownerSubjectId"] = owner_subject
    dsh_version = _text(answer, "dshVersion")
    if dsh_version:
        state["dshVersion"] = dsh_version
    viewer_subject = _text(viewer, "subjectId")
    if viewer_subject:
        state["viewerSubjectId"] = viewer_subject
    viewer_name = _text(viewer, "displayName")
    if viewer_name:
        state["viewerDisplayName"] = viewer_name

    if share is not None:
        state["shareId"] = share.get("shareId")
        state["sessionIds"] = list(share.get("sessionIds", []))
        state["sessionTitle"] = share.get("sessionTitle")
        state["online"] = bool(share.get("online", False))

    return state


__all__ = ["read_viewer_state"]
