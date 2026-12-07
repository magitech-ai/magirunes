# ruff: noqa: E501
"""The share record the owner host persists and every extracted owner module reads.

Ports ``packages/experimental/liveshare/src/host/owner-types.ts``.

The type lives apart from the plugin assembly so the persistence, Relay authority, HTTP, and
supervision modules do not import the assembly they are wired into.
"""

from __future__ import annotations

from typing import Literal, TypedDict

from magirunes.experimental.liveshare.fork_policy import ViewerSessionMode
from magirunes.experimental.liveshare.viewer_capability_types import ViewerPluginPolicy


class ShareAccessSelection(TypedDict):
    """One viewer identity selected by a share's ACL, resolved from its canonical key."""

    provider_id: str
    tenant_id: str
    subject_id: str
    identity_key: str


# Whether this host currently holds an owner credential the Relay will accept.
#
# `relay-unsupported` means the Relay at this address predates identity binding: the host refuses to
# create shares there instead of publishing one anonymously, and no amount of verifying locally
# would help until the deployment is upgraded.
OwnerIdentityState = str  # 'verified' | 'expired' | 'unverified' | 'relay-unsupported'


class ClaimOutcome(TypedDict):
    """Result of binding this host's existing shares to its verified identity."""

    claimed: int  # Shares the Relay bound to this identity.
    skipped: (
        int  # Shares already bound to this identity, so the Relay left them untouched.
    )


class OwnerIdentityStatus(TypedDict, total=False):
    """One owner identity report. The credential itself is never part of it."""

    state: OwnerIdentityState
    # Relay base URL the credential is bound to. A host keeps one credential per Relay address and
    # never presents it to another, so a viewer of this field compares it with the active address.
    relay: str
    # Provider display name, when the credential carries one.
    display_name: str | None
    # Verified subject id, which a client may show as the identity label.
    subject_id: str | None
    # Provider-issued avatar URL the credential carried, when it carried one.
    avatar_url: str | None
    # ISO expiry of the credential currently held.
    expires_at: str | None
    # True when this report followed a renewal that pushed the expiry out.
    renewed: bool | None
    # Automatic claim result, present once this host has run a claim pass.
    claim: ClaimOutcome | None


class ShareAccessSummary(TypedDict):
    """The ACL one share carried when it was stored, as both the loader and the owner view read it."""

    mode: str  # 'open' | 'selected'
    selected: list[ShareAccessSelection]
    deployment_allowed_subject_ids: list[str]
    share_allowed_subject_ids: list[str]
    broadened_by_deployment_subjects: bool
    identity_key_acl: Literal[True]


class OwnerShare(TypedDict):
    """One share this host keeps in its owner state, as the worker and the client both read it."""

    share_id: str
    # Every source Session this share serves, primary first.
    #
    # The first entry is the Session the Relay registers and the viewer page opens first; read it
    # through `primary_session_id_of` rather than keeping a second id field. The share's tier, fork
    # switch, lifetime, ACL, and exposed endpoints apply to all sources, and a viewer sees each
    # source plus its own forks.
    session_ids: list[str]
    session_title: str
    access_mode: str  # 'open' | 'selected'
    link: str
    # Relay base URL this share was published to; an owner override never rewrites existing shares.
    relay: str
    gateway_token: str
    allowed_subject_ids: list[str]
    access: ShareAccessSummary | None
    revision: int
    created_at: str
    # ISO time after which the Relay denies viewers; absent means the share never expires.
    expires_at: str | None
    # Whether an admitted viewer may fork this share; false unless the owner turned it on.
    #
    # Independent of the tier: forking is its own switch, so a view-tier share may allow it and a
    # writable one may refuse it.
    allows_fork: bool
    # Which of the two tiers this share carries, as the owner chose it.
    #
    # `view` reads the source session and drives its loop inside the granted workspace without
    # writing it; `write` also modifies the files inside that workspace.
    session_mode: ViewerSessionMode
    # Plugin endpoints this share exposes to its viewers, grouped by declaring plugin.
    #
    # Absent means the owner exposed none: the endpoints plugins offer stay refused. A selection
    # grants nothing on its own — the `share-viewer` policy intersects it with the plugin's live
    # declaration.
    viewer_plugins: list[ViewerPluginPolicy] | None
    # Whether every installed plugin's methods are open; absent reads as none.
    viewer_plugin_access: str | None  # 'all' | 'none' | 'custom'
    online: bool


__all__ = [
    "ClaimOutcome",
    "OwnerIdentityState",
    "OwnerIdentityStatus",
    "OwnerShare",
    "ShareAccessSelection",
    "ShareAccessSummary",
]
