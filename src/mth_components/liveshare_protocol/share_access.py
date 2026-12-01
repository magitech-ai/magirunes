# ruff: noqa: E501
"""Committed Relay authority for one share, and the actor that asserts a viewer.

Ports the wire subset of
``packages/experimental/liveshare-protocol/src/tunnel-protocol.ts`` that the owner
host reads: the committed access-state frame a Relay states, and the authenticated
viewer actor it asserts on each forwarded request.

The wire uses camelCase field names; this package owns the translation into the
snake_case shape the rest of the Python port reads.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, NotRequired, TypedDict, TypeGuard

_MAX_SAFE_INTEGER = 2**53 - 1


class ShareRpcActorBase(TypedDict):
    """Required identity fields the Relay asserts for one forwarded request."""

    provider_id: str
    tenant_id: str
    subject_id: str


class ShareRpcActor(ShareRpcActorBase, total=False):
    """Authenticated viewer identity the Relay asserts for one forwarded request."""

    # Presentation data only: attribution may show it, while authorization uses the triple.
    display_name: str
    # Owner-verifiable credential, when the deployment's data path has no in-band authority.
    credential: str


class ShareAccessStateFrame(TypedDict):
    """Committed Relay authority for one share, scoped to the socket carrying it."""

    type: Literal["share-access-state"]
    # Monotonic durable Relay store revision.
    version: int
    access_mode: Literal["open", "selected"]
    allowed_subject_ids: list[str]
    # The current tiers are ``view`` and ``write``; any other value is rejected.
    session_mode: Literal["view", "write"]
    # Whether this share lets an admitted viewer fork it. Absent means no forking.
    allows_fork: NotRequired[bool]
    expires_at: NotRequired[str]


def _is_safe_integer(value: Any) -> TypeGuard[int]:
    """Whether a value is an integer JavaScript could represent exactly."""
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and -_MAX_SAFE_INTEGER <= value <= _MAX_SAFE_INTEGER
    )


def _is_subject_ids(value: Any) -> TypeGuard[list[str]]:
    """Whether a value is a list of non-empty subject ids."""
    return isinstance(value, list) and all(
        isinstance(item, str) and item != "" for item in value
    )


def _is_iso_time(value: Any) -> bool:
    """Whether a value parses as an ISO time a reader can enforce."""
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def parse_share_access_state(value: Any) -> ShareAccessStateFrame | None:
    """Validate one committed Relay authority snapshot at wire ingress.

    Reads the camelCase wire shape and returns the snake_case frame the owner host
    reads. Any invalid authority field refuses the whole snapshot.
    """
    if not isinstance(value, dict):
        return None
    if value.get("type") != "share-access-state":
        return None
    version = value.get("version")
    if not _is_safe_integer(version) or version < 0:
        return None
    if value.get("accessMode") not in ("open", "selected"):
        return None
    allowed = value.get("allowedSubjectIds")
    if not _is_subject_ids(allowed):
        return None
    if value.get("sessionMode") not in ("view", "write"):
        return None
    allows_fork = value.get("allowsFork")
    if "allowsFork" in value and not isinstance(allows_fork, bool):
        return None
    expires_at = value.get("expiresAt")
    if "expiresAt" in value and not _is_iso_time(expires_at):
        return None
    frame: ShareAccessStateFrame = {
        "type": "share-access-state",
        "version": version,
        "access_mode": value["accessMode"],
        "allowed_subject_ids": list(allowed),
        "session_mode": value["sessionMode"],
    }
    if isinstance(allows_fork, bool):
        frame["allows_fork"] = allows_fork
    if isinstance(expires_at, str):
        frame["expires_at"] = expires_at
    return frame


__all__ = [
    "ShareAccessStateFrame",
    "ShareRpcActor",
    "ShareRpcActorBase",
    "parse_share_access_state",
]
