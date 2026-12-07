"""Owner state: the shares this host restores and the Relay rows it still owes.

One JSON document holds the relay override, the instance id, every share this host
publishes, and every deletion not yet delivered to a Relay. Reads are fail-closed:
an unreadable or malformed file fails the start rather than restoring a share with
an authority this host cannot prove. Writes are serialized per file and commit a
whole document with an atomic replace.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypedDict
from urllib.parse import quote, urlsplit, urlunsplit

from magirunes.experimental.liveshare.owner_types import OwnerShare

VERSION = 1


class OwnerStateError(Exception):
    """An owner state file cannot be trusted."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PendingRelayRemoval(TypedDict):
    """A Relay row this host stopped but has not deleted there yet."""

    relay: str
    share_id: str
    gateway_token: str


@dataclass
class LoadedOwnerState:
    """Everything the owner host needs to survive a restart."""

    instance_id: str
    relay_url: str | None = None
    shares: dict[str, OwnerShare] = field(default_factory=dict)
    pending_removals: dict[str, PendingRelayRemoval] = field(default_factory=dict)


def normalize_relay_url(value: str) -> str:
    """Canonicalize a public Relay base URL, or refuse an unsafe one."""
    if not value:
        raise OwnerStateError("relay-url-empty", "liveshare relayUrl must not be empty")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise OwnerStateError(
            "relay-url-scheme", "liveshare relayUrl must be an absolute http(s) URL"
        )
    if parts.username or parts.password:
        raise OwnerStateError(
            "relay-url-credentials", "liveshare relayUrl must not include credentials"
        )
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path.rstrip("/"), "", "")
    ).rstrip("/")


def stored_access_mode(mode: Any) -> Literal["open", "selected"]:
    """Read a stored access mode, mapping the retired `approval` spelling."""
    return "selected" if mode == "approval" else mode


def restored_session_ids(value: dict[str, Any]) -> list[str]:
    """Read a share's sources, accepting records written before there were many."""
    ids = value.get("sessionIds")
    if (
        isinstance(ids, list)
        and ids
        and all(isinstance(item, str) and item for item in ids)
    ):
        return list(ids)
    legacy = value.get("sessionId")
    return [legacy] if isinstance(legacy, str) and legacy else []


def _instance_id() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(9)).decode("ascii").rstrip("=")


def _valid_access(value: Any) -> bool:
    if value is None:
        return True
    if not isinstance(value, dict):
        return False
    if stored_access_mode(value.get("mode")) not in ("open", "selected"):
        return False
    selected = value.get("selected")
    if not isinstance(selected, list):
        return False
    return all(
        isinstance(item, dict) and isinstance(item.get("identity_key"), str)
        for item in selected
    )


def _valid_policies(value: Any) -> bool:
    if value is None:
        return True
    if not isinstance(value, list):
        return False
    for entry in value:
        if not isinstance(entry, dict):
            return False
        if not isinstance(entry.get("plugin"), str) or not entry["plugin"]:
            return False
        if entry.get("mode") not in ("all", "none", "custom", "selected"):
            return False
        endpoints = entry.get("endpoints")
        if endpoints is not None and not (
            isinstance(endpoints, list)
            and all(isinstance(item, str) for item in endpoints)
        ):
            return False
    return True


def _valid_share(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    if not isinstance(value.get("shareId"), str) or not value["shareId"]:
        return False
    if not restored_session_ids(value):
        return False
    if not isinstance(value.get("sessionTitle"), str):
        return False
    if stored_access_mode(value.get("accessMode")) not in ("open", "selected"):
        return False
    if not isinstance(value.get("relay"), str) or not value["relay"]:
        return False
    if not isinstance(value.get("gatewayToken"), str) or not value["gatewayToken"]:
        return False
    subjects = value.get("allowedSubjectIds")
    if not isinstance(subjects, list) or not all(
        isinstance(item, str) and item for item in subjects
    ):
        return False
    if not isinstance(value.get("createdAt"), str):
        return False
    if value.get("expiresAt") is not None and not isinstance(value["expiresAt"], str):
        return False
    if value.get("allowsFork") is not None and not isinstance(
        value["allowsFork"], bool
    ):
        return False
    if value.get("sessionMode") not in (None, "view", "write"):
        return False
    return _valid_access(value.get("access")) and _valid_policies(
        value.get("viewerPlugins")
    )


def _share_from_stored(value: dict[str, Any]) -> OwnerShare:
    relay = normalize_relay_url(value["relay"])
    share_id = value["shareId"]
    session_mode: Literal["view", "write"] = (
        "write" if value.get("sessionMode") == "write" else "view"
    )
    share: OwnerShare = {
        "share_id": share_id,
        "session_ids": restored_session_ids(value),
        "session_title": value["sessionTitle"],
        "access_mode": stored_access_mode(value["accessMode"]),
        "link": f"{relay}/?shareId={quote(share_id, safe='')}",
        "relay": relay,
        "gateway_token": value["gatewayToken"],
        "allowed_subject_ids": list(value["allowedSubjectIds"]),
        "access": value.get("access"),
        "revision": 1,
        "created_at": value["createdAt"],
        "expires_at": value.get("expiresAt"),
        "allows_fork": value.get("allowsFork") is True,
        "session_mode": session_mode,
        "viewer_plugins": list(value["viewerPlugins"])
        if value.get("viewerPlugins")
        else None,
        "viewer_plugin_access": value.get("viewerPluginAccess"),
        "online": False,
    }
    return share


def load_owner_state(path: str | Path) -> LoadedOwnerState:
    """Load owner state from disk, or build a fresh state when no file exists."""
    file = Path(path)
    if not file.is_file():
        return LoadedOwnerState(instance_id=_instance_id())
    try:
        document: Any = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise OwnerStateError(
            "invalid-state", f"invalid owner state file {file}"
        ) from None
    if not isinstance(document, dict) or not isinstance(document.get("shares"), list):
        raise OwnerStateError("invalid-state", f"invalid owner state file {file}")
    relay_url = document.get("relayUrl")
    if relay_url is not None and not isinstance(relay_url, str):
        raise OwnerStateError("invalid-state", f"invalid owner state file {file}")
    if isinstance(relay_url, str):
        relay_url = normalize_relay_url(relay_url)
    instance_id = document.get("instanceId")
    if not isinstance(instance_id, str) or not instance_id:
        instance_id = _instance_id()
    shares: dict[str, OwnerShare] = {}
    for value in document["shares"]:
        if not _valid_share(value):
            raise OwnerStateError("invalid-state", f"invalid owner state file {file}")
        share = _share_from_stored(value)
        shares[share["share_id"]] = share
    pending: dict[str, PendingRelayRemoval] = {}
    removals = document.get("pendingRemovals", [])
    if not isinstance(removals, list):
        raise OwnerStateError("invalid-state", f"invalid owner state file {file}")
    for value in removals:
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("relay"), str)
            or not value["relay"]
            or not isinstance(value.get("shareId"), str)
            or not value["shareId"]
            or not isinstance(value.get("gatewayToken"), str)
            or not value["gatewayToken"]
        ):
            raise OwnerStateError("invalid-state", f"invalid owner state file {file}")
        pending[value["shareId"]] = {
            "relay": normalize_relay_url(value["relay"]),
            "share_id": value["shareId"],
            "gateway_token": value["gatewayToken"],
        }
    return LoadedOwnerState(instance_id, relay_url, shares, pending)


_writes: dict[str, asyncio.Lock] = {}


def _lock_for(path: str) -> asyncio.Lock:
    if path not in _writes:
        _writes[path] = asyncio.Lock()
    return _writes[path]


def _persist(
    path: Path,
    relay_url: str | None,
    instance_id: str,
    shares: dict[str, OwnerShare],
    pending_removals: dict[str, PendingRelayRemoval],
) -> None:
    persisted: list[dict[str, Any]] = []
    for share in shares.values():
        entry: dict[str, Any] = {
            "shareId": share["share_id"],
            "sessionIds": list(share["session_ids"]),
            "sessionTitle": share["session_title"],
            "accessMode": share["access_mode"],
            "relay": share["relay"],
            "gatewayToken": share["gateway_token"],
            "allowedSubjectIds": list(share["allowed_subject_ids"]),
            "createdAt": share["created_at"],
            "sessionMode": share["session_mode"],
        }
        if share["access"] is not None:
            entry["access"] = share["access"]
        if share["expires_at"] is not None:
            entry["expiresAt"] = share["expires_at"]
        if share["allows_fork"]:
            entry["allowsFork"] = True
        if share["viewer_plugins"]:
            entry["viewerPlugins"] = share["viewer_plugins"]
        if share["viewer_plugin_access"] is not None:
            entry["viewerPluginAccess"] = share["viewer_plugin_access"]
        persisted.append(entry)
    document: dict[str, Any] = {
        "version": VERSION,
        "instanceId": instance_id,
        "shares": persisted,
    }
    if relay_url is not None:
        document["relayUrl"] = relay_url
    if pending_removals:
        document["pendingRemovals"] = [
            {
                "relay": item["relay"],
                "shareId": item["share_id"],
                "gatewayToken": item["gateway_token"],
            }
            for item in pending_removals.values()
        ]
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        Path(name).replace(path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


async def write_owner_state(
    path: str | Path,
    relay_url: str | None,
    instance_id: str,
    shares: dict[str, OwnerShare],
    pending_removals: dict[str, PendingRelayRemoval],
) -> None:
    """Commit one owner state document, serialized so the newest write lands last."""
    target = Path(path)
    async with _lock_for(str(target)):
        _persist(target, relay_url, instance_id, shares, pending_removals)


__all__ = [
    "VERSION",
    "LoadedOwnerState",
    "OwnerStateError",
    "PendingRelayRemoval",
    "load_owner_state",
    "normalize_relay_url",
    "restored_session_ids",
    "stored_access_mode",
    "write_owner_state",
]
