# ruff: noqa: E501
"""Values the relay owns about one share, and the fail-closed defaults it publishes with.

The relay is the authority for admission: an owner registers a share, and every viewer
read is judged against the ACL, tier and deadline the relay holds. Nothing here trusts a
browser-supplied identity or a caller-supplied tier.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime
from typing import Any, Literal, TypedDict

from magirunes.experimental.liveshare_protocol import identity_key_of
from magirunes.experimental.liveshare_protocol.identity import IdentityTriple

# A share starts view-only with forking off, whatever an older client asks for.
DEFAULT_SESSION_MODE = "view"
DEFAULT_ALLOWS_FORK = False


class ShareRecord(TypedDict):
    """One share as the relay stores it."""

    share_id: str
    # Canonical identity key of the owner the relay authenticated.
    owner_key: str
    session_ids: list[str]
    session_title: str
    relay: str
    # Hash of the gateway token; the token itself is shown to the owner exactly once.
    gateway_token_hash: str
    access_mode: Literal["open", "selected"]
    # Subject ids or canonical identity keys the share names.
    allowed_subject_ids: list[str]
    session_mode: Literal["view", "write"]
    allows_fork: bool
    expires_at: str | None
    revision: int
    created_at: str


class RelayError(Exception):
    """A stable, machine-routable relay failure."""

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def new_gateway_token() -> str:
    """Mint the bearer token an owner gateway uses to read its own share."""
    return secrets.token_urlsafe(32)


def gateway_token_hash(token: str) -> str:
    """Hash a gateway token for storage."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def now_iso() -> str:
    """Current UTC time in the ISO form the relay stores."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def parse_iso(value: Any) -> datetime | None:
    """Read one ISO deadline, or None for an absent or unparseable one."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def share_expired(share: ShareRecord, now: datetime | None = None) -> bool:
    """Whether a share's deadline has passed."""
    deadline = parse_iso(share["expires_at"])
    if deadline is None:
        return False
    return deadline <= (now or datetime.now(UTC))


def viewer_admitted(share: ShareRecord, viewer: IdentityTriple) -> bool:
    """Whether one authenticated viewer still holds admission to a share.

    An empty ACL on an open share admits the whole organization; an empty ACL on a
    selected share admits nobody. A named ACL admits by subject id or by canonical
    identity key, never by a browser-supplied display value.
    """
    if share_expired(share):
        return False
    acl = share["allowed_subject_ids"]
    if len(acl) == 0:
        return share["access_mode"] == "open"
    return viewer.subject_id in acl or identity_key_of(viewer) in acl


def drivable_mode(share: ShareRecord) -> Literal["view", "write"]:
    """The tier a viewer may drive, as the relay reports it to the owner host."""
    return "write" if share["session_mode"] == "write" else "view"


def access_state_of(share: ShareRecord) -> dict[str, Any]:
    """Project one share as the access-state frame the owner host adopts."""

    state: dict[str, Any] = {
        "version": share["revision"],
        "accessMode": share["access_mode"],
        "allowedSubjectIds": list(share["allowed_subject_ids"]),
        "sessionMode": share["session_mode"],
        "allowsFork": share["allows_fork"],
    }
    if share["expires_at"] is not None:
        state["expiresAt"] = share["expires_at"]
    return state


def viewer_context_of(share: ShareRecord) -> dict[str, Any]:
    """Project one share as the viewer-context answer a viewer page reads.

    The shape matches what ``read_viewer_capabilities`` consumes: a ``capabilities``
    object carrying the tier and the fork switch. The tier is the drivable one, so a
    share the relay has narrowed never grants more than the page may drive.
    """
    return {
        "shareId": share["share_id"],
        "sessionTitle": share["session_title"],
        "capabilities": {
            "sessionMode": drivable_mode(share),
            "fork": {"allowed": share["allows_fork"]},
        },
    }


def public_share_of(share: ShareRecord) -> dict[str, Any]:
    """Project one share for a viewer, without credentials or owner identity."""
    return {
        "shareId": share["share_id"],
        "sessionIds": list(share["session_ids"]),
        "sessionTitle": share["session_title"],
        "accessMode": share["access_mode"],
        "sessionMode": drivable_mode(share),
        "allowsFork": share["allows_fork"],
        "expiresAt": share["expires_at"],
        "revision": share["revision"],
    }


def validate_share_fields(  # noqa: PLR0912 -- one branch per owner-writable field
    body: dict[str, Any], *, creating: bool
) -> dict[str, Any]:
    """Read and bound the fields an owner may set; refuse everything else.

    @param body - Owner-supplied fields.
    @param creating - Whether this is a create rather than an update.
    @returns Validated fields, with the fail-closed defaults filled in.
    """
    result: dict[str, Any] = {}
    if creating or "session_title" in body:
        title = body.get("session_title")
        if not isinstance(title, str) or not title:
            raise RelayError(
                "invalid-share", "session_title must be a non-empty string", 400
            )
        result["session_title"] = title
    if creating or "session_ids" in body:
        session_ids = body.get("session_ids")
        if (
            not isinstance(session_ids, list)
            or not session_ids
            or not all(isinstance(item, str) and item for item in session_ids)
        ):
            raise RelayError(
                "invalid-share", "session_ids must list non-empty session ids", 400
            )
        result["session_ids"] = list(session_ids)
    if creating or "access_mode" in body:
        mode = body.get("access_mode", "open")
        if mode not in ("open", "selected"):
            raise RelayError(
                "invalid-share", "access_mode must be open or selected", 400
            )
        result["access_mode"] = mode
    if creating or "allowed_subject_ids" in body:
        subjects = body.get("allowed_subject_ids", [])
        if not isinstance(subjects, list) or not all(
            isinstance(item, str) and item for item in subjects
        ):
            raise RelayError("invalid-share", "allowed_subject_ids must list ids", 400)
        result["allowed_subject_ids"] = list(subjects)
    if creating or "session_mode" in body:
        tier = body.get("session_mode", DEFAULT_SESSION_MODE)
        if tier not in ("view", "write"):
            raise RelayError("invalid-share", "session_mode must be view or write", 400)
        result["session_mode"] = tier
    if creating or "allows_fork" in body:
        fork = body.get("allows_fork", DEFAULT_ALLOWS_FORK)
        if not isinstance(fork, bool):
            raise RelayError("invalid-share", "allows_fork must be a boolean", 400)
        result["allows_fork"] = fork
    if creating or "expires_at" in body:
        expiry = body.get("expires_at")
        if expiry is not None and parse_iso(expiry) is None:
            raise RelayError("invalid-share", "expires_at must be an ISO time", 400)
        result["expires_at"] = expiry
    return result


__all__ = [
    "DEFAULT_ALLOWS_FORK",
    "DEFAULT_SESSION_MODE",
    "RelayError",
    "ShareRecord",
    "access_state_of",
    "drivable_mode",
    "gateway_token_hash",
    "new_gateway_token",
    "now_iso",
    "parse_iso",
    "public_share_of",
    "share_expired",
    "validate_share_fields",
    "viewer_admitted",
    "viewer_context_of",
]
