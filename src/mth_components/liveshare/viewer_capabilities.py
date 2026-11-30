"""Fail-closed viewer tier reader.

Ports ``packages/experimental/liveshare/src/client/viewer-capabilities.ts``.
An answer the page cannot read never raises the viewer's tier above `view`.
"""

from __future__ import annotations

from typing import Any

SESSION_MODES = ("view", "write")
PAGE_WIDE_REFUSALS = frozenset(
    {"share-stopped", "share-expired", "viewer-not-authorized"}
)


def read_session_mode(value: Any) -> str | None:
    """Read one tier a host reported; the withdrawn `fork-readonly` reads as view."""
    if value == "fork-readonly":
        return "view"
    return value if isinstance(value, str) and value in SESSION_MODES else None


def _text(source: dict[str, Any] | None, key: str) -> str | None:
    value = source.get(key) if source else None
    return value if isinstance(value, str) and value else None


def _read_mode(capabilities: dict[str, Any] | None) -> dict[str, Any]:
    fork = capabilities.get("fork") if capabilities else None
    fork_record = fork if isinstance(fork, dict) else None
    reason = _text(capabilities, "sessionModeReason") or _text(fork_record, "reason")
    named = read_session_mode(capabilities.get("sessionMode") if capabilities else None)
    if named is not None:
        return {"mode": named, **({"reason": reason} if reason else {})}
    return {"mode": "view", **({"reason": reason} if reason else {})}


def read_viewer_capabilities(context: Any) -> dict[str, Any]:
    """Read the tier one context answer grants, starting at the narrowest one."""
    if not isinstance(context, dict):
        return {"mode": "view", "unconfirmed": True}
    capabilities = context.get("capabilities")
    if not isinstance(capabilities, dict):
        return {"mode": "view", "unconfirmed": True}
    return _read_mode(capabilities)


__all__ = [
    "PAGE_WIDE_REFUSALS",
    "SESSION_MODES",
    "read_session_mode",
    "read_viewer_capabilities",
]
