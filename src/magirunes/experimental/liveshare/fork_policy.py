# ruff: noqa: E501
"""Who may fork a shared session, at which boundary, and under which permission ceiling.

Ports ``packages/experimental/liveshare/src/host/fork-policy.ts``.

A fork creates a new session that the viewer owns, while the source session stays untouched, so
this decision is the security core of the capability: it binds the child to the trusted viewer
subject the Relay asserted and to the share that granted it, refuses anything the share did not
authorize, and states the ceiling the child runs under.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal, TypedDict

from magirunes.experimental.liveshare.shared_tools import shared_tool_names
from magirunes.experimental.liveshare.viewer_capability_types import ViewerPluginPolicy

# What a viewer may do with the shared Session.
#
# Two tiers, the same two the owner's own permission presets name: `view` reads the shared Session
# and drives its loop inside the granted workspace without writing it, and `write` also modifies the
# files inside that workspace. Both tiers drive the loop; neither reconfigures the Session the owner
# runs. Forking is not a tier: `ForkShareState.allows_fork` carries that switch on its own.
ViewerSessionMode = str  # 'view' | 'write'


def mode_allows_session_write(mode: ViewerSessionMode) -> bool:
    """Whether one mode includes writing the source session."""
    return mode == "write"


def parse_session_mode(value: Any) -> ViewerSessionMode | None:
    """Read one mode from owner input, keeping the compatibility rules in one place."""
    if value is None:
        return None
    return value if value in ("view", "write") else None


# Trusted viewer identity a Relay asserted for one request; never a browser-supplied value.
class ForkViewer(TypedDict):
    provider_id: str
    tenant_id: str
    subject_id: str


# What the Relay knows about the share a fork request arrived through.
class ForkShareState(TypedDict):
    share_id: str
    # Source Sessions this share serves, primary first; a fork may only ever fork one of them.
    session_ids: list[str]
    # Whether the owner allowed forking at all.
    #
    # Independent of the tier: a view-tier share may allow it, and a writable one may refuse it.
    # A stored record that omits it reads as off at the boundary that loads the record.
    allows_fork: bool
    # Whether the Relay admitted this viewer to the share, decided by its own mode-aware admission.
    #
    # Passed in rather than inferred from the ACL: a selected share that named nobody has an empty
    # ACL exactly like an organization-wide open share, so an empty set cannot stand in for admission.
    viewer_admitted: bool
    # Tier the owner configured for this share, when the host knows it.
    #
    # Absent means the host cannot tell, and nothing is driven and no fork is installed: a share
    # whose tier cannot be established never grants more than reading.
    session_mode: ViewerSessionMode | None
    stopped: bool
    expires_at: str | None
    # Plugin endpoints this share's owner selected for its viewers, grouped by declaring plugin.
    #
    # Absent means the owner exposed none, and the endpoints plugins offer stay refused. This is the
    # grant: the `share-viewer` policy exposes a plugin endpoint only where this selection and the
    # plugin's live declaration both name it.
    viewer_plugins: list[ViewerPluginPolicy] | None
    # Global switch over every installed plugin's methods; absent reads as none.
    viewer_plugin_access: str | None  # 'all' | 'none' | 'custom'


# One fork attempt, already carried over the Relay channel with trusted metadata.
class ForkRequest(TypedDict):
    share_id: str
    # Session the caller believes it is forking; must be one of the share's sources.
    source_session_id: str
    # Completed prefix to fork at; absent forks the whole committed history.
    at_seq: int | None
    # Stable key so a retried creation returns the same child instead of making another.
    request_key: str


# Outcome of one fork authorization.
ForkDecision = dict[
    str, Any
]  # { ok: True, boundary, ceiling, request_key } | { ok: False, code, message }

# Stable refusals a caller can act on without reading prose.
ForkRefusal = str  # 'share-not-found' | 'share-stopped' | 'share-expired' | 'fork-not-permitted' | 'viewer-not-authorized' | 'source-session-mismatch'


class ForkCeiling(TypedDict):
    """Capabilities a forked session runs under.

    A fork must never inherit the source session's ability to change the owner's machine: this list
    is the ceiling the Host enforces on the child, not a set of settings a client may raise.
    """

    read_only: Literal[True]
    allowed_tools: list[str]
    denied_capabilities: list[str]


# The ceiling for a shared Session's view tier.
#
# Every tool here reads files or has no local file effect; the enforcement layers install a confined
# replacement for each name and refuse the rest. Tools that could act on the owner's machine or the
# owner's session state stay absent: `bash` is excluded because an arbitrary shell cannot be bounded
# to a workspace here, and the schedule, computer-use, and plugin-manager capabilities are
# capabilities the Host itself owns rather than workspace file operations. Paths every listed tool
# declares are resolved and checked against the granted workspace before it runs.
READ_ONLY_FORK_CEILING: ForkCeiling = {
    "read_only": True,
    "allowed_tools": shared_tool_names("view"),
    "denied_capabilities": [
        "bash",
        "pwsh",
        "cua",
        "plugin_manager",
        "schedule_create",
        "schedule_list",
        "schedule_delete",
        "schedule_update",
        "write",
        "edit",
        "settings_write",
        "credentials",
        "plugin_self_modification",
        "subagent",
        "workspace_write",
        "share_management",
    ],
}

# The ceiling a write-mode scope runs under: the same read surface, plus the two file-mutation tools
# the installation bounds itself. The installation replaces the deployment's `write` and `edit` with
# bodies that publish only inside the granted workspace, so "may write" never means "may write
# anywhere the owner can".
WRITE_FORK_CEILING: ForkCeiling = {
    **READ_ONLY_FORK_CEILING,
    "allowed_tools": shared_tool_names("write"),
    "denied_capabilities": [
        name
        for name in READ_ONLY_FORK_CEILING["denied_capabilities"]
        if name not in ("write", "edit")
    ],
}


def decide_fork(
    share: ForkShareState | None,
    request: ForkRequest,
    now: int,
) -> ForkDecision:
    """Decide one fork request.

    @param share - Share state the Relay vouched for.
    @param request - Fork request, including the session the caller named.
    @param now - Current epoch milliseconds, so expiry is judged against the caller's clock source.
    @returns An allowed decision carrying the boundary and ceiling, or a typed refusal.
    """
    if share is None or share["share_id"] != request["share_id"]:
        return {
            "ok": False,
            "code": "share-not-found",
            "message": "share is not registered",
        }
    if share["stopped"]:
        return {"ok": False, "code": "share-stopped", "message": "share is stopped"}
    if is_expired(share["expires_at"], now):
        return {"ok": False, "code": "share-expired", "message": "share has expired"}
    if not share["allows_fork"]:
        return {
            "ok": False,
            "code": "fork-not-permitted",
            "message": "the owner has not allowed forking this share",
        }
    if not share["viewer_admitted"]:
        return {
            "ok": False,
            "code": "viewer-not-authorized",
            "message": "viewer may not fork this share",
        }
    # The share names its own sources, so a caller cannot point a fork at another session it can name.
    if request["source_session_id"] not in share["session_ids"]:
        return {
            "ok": False,
            "code": "source-session-mismatch",
            "message": "the requested session is not one this share carries",
        }
    return {
        "ok": True,
        "boundary": request["at_seq"] if request["at_seq"] is not None else 0,
        "ceiling": READ_ONLY_FORK_CEILING,
        "request_key": request["request_key"],
    }


# Whether one share's deadline has passed.
#
# Exported because every path that acts on a share's behalf re-reads that share before it acts: a
# fork decision and a shared Session's own prompt both have to refuse an expired share the same way.
#
# @param expires_at - ISO deadline the owner set, or undefined when the share never expires.
# @param now - Epoch milliseconds to judge against.
# @returns True when the deadline exists and has passed.
def is_expired(expires_at: str | None, now: int) -> bool:
    if expires_at is None:
        return False

    try:
        parsed = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        # An unparseable deadline states no expiry, as the reference's Date.parse
        # check does; it must never turn a share into an expired one.
        return False
    if parsed.tzinfo is None:
        # ISO text without an offset is UTC on the wire, not the host's local time.
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp() * 1000 <= now


__all__ = [
    "READ_ONLY_FORK_CEILING",
    "WRITE_FORK_CEILING",
    "ForkCeiling",
    "ForkDecision",
    "ForkRefusal",
    "ForkRequest",
    "ForkShareState",
    "ForkViewer",
    "ViewerSessionMode",
    "decide_fork",
    "is_expired",
    "mode_allows_session_write",
    "parse_session_mode",
]
