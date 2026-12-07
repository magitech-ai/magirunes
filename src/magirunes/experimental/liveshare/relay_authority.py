# ruff: noqa: E501
"""The Relay's statement of one share's access, and the reads that adopt it.

Ports ``packages/experimental/liveshare/src/host/relay-authority.ts``.

A share's ACL, tier, and expiry belong to the Relay once it states them, so this
module holds the last state frame it reported, fences each read against the
generation of the share it was for, and decides whether a viewer still holds the
admission a frame describes.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast

import httpx

from magirunes.experimental.liveshare.fork_policy import ViewerSessionMode, is_expired
from magirunes.experimental.liveshare.fork_registry import ForkRegistry
from magirunes.experimental.liveshare.owner_types import (
    OwnerShare,
    ShareAccessSelection,
    ShareAccessSummary,
)
from magirunes.experimental.liveshare.relay_fetch import RelayFetch
from magirunes.experimental.liveshare.relay_fetch import (
    relay_fetch as default_relay_fetch,
)
from magirunes.experimental.liveshare.viewer_read import ViewerReadService
from magirunes.experimental.liveshare.wire_json import is_record
from magirunes.experimental.liveshare_protocol import (
    IdentityActor,
    IdentityTriple,
    ShareAccessStateFrame,
    ShareRpcActor,
    identity_from_key,
    identity_key_of,
    parse_share_access_state,
)

# The two share records a requester can be judged against: the owner's own record
# and the Relay's committed frame. Both carry the two admission fields.
AdmissionRecord = OwnerShare | ShareAccessStateFrame


@dataclass(frozen=True)
class RelayAuthorityRead:
    """What one authoritative Relay read of a share produced.

    A read that fails states nothing the previous one did not: only the Relay
    answering that it has no such share ends the work admitted against it.
    Unavailability closes no stream and stops no turn, because a timeout or a
    restart of the Relay says nothing about the owner's own Session. A refusal —
    401 or 403 — does end admission without ending the owner's turn: the Relay
    will not admit anything else through this share, while the turn the owner
    started runs against the owner's own tools. Every failure reports ``ok``
    false; the difference is what this host already did about it.
    """

    ok: bool
    access_state: ShareAccessStateFrame | None = None


@dataclass(frozen=True)
class RelayAuthorityAnswer:
    """What one HTTP answer from a Relay states about one share."""

    kind: str  # 'state' | 'missing' | 'refused' | 'unavailable'
    access_state: ShareAccessStateFrame | None = None


@dataclass
class RelayAuthorityDeps:
    """Host state one Relay authority read and the frames it adopts read."""

    # Shares this host publishes, which a frame and a read both update or verify.
    owner_shares: dict[str, OwnerShare]
    # Whether the host has been disposed.
    disposed: Callable[[], bool]
    # Children this host created, whose grants a narrowed frame ends.
    forks: ForkRegistry
    # This host's own identity, used to read subject ids as identities.
    owner_identity: IdentityActor | None
    # Subjects this deployment admits to every share.
    allowed_subject_ids: list[str]
    # The viewer reader, which releases work admitted against a superseded snapshot.
    viewer_read: Callable[[], ViewerReadService]
    # Tell remote access that reader answers may have changed.
    access_changed: Callable[[], None]
    # Stop the running turn one share may no longer drive.
    cancel_share_turn: Callable[[str, str | None], None]
    # Stop child work whose grant is narrowed or removed.
    cancel_child_turns: Callable[[str, ShareRpcActor | None], None]
    # Arm or re-arm one share's expiry cancellation.
    schedule_share_expiry: Callable[[OwnerShare], None]
    # Reconcile one Session's sandbox after its shares' tiers, deadlines, or admissions changed.
    reconcile_source_access: Callable[[str], None]
    # Relay transport owned by this share host; absent callers use the module transport.
    relay_fetch: RelayFetch | None = None
    # Deadline one authoritative read is bounded by.
    relay_timeout: float = 5.0
    # Clock source, so expiry is judged against the caller's own time.
    now: Callable[[], int] = field(
        default_factory=lambda: lambda: int(time.time() * 1000)
    )


class RelayAuthorityError(Exception):
    """A share's authority could not be read when a caller required it."""


def same_string_set(left: list[str], right: list[str]) -> bool:
    """Whether two string lists name the same values, ignoring order."""
    if len(left) != len(right):
        return False
    values = set(left)
    return all(value in values for value in right)


def requester_still_admitted(share: AdmissionRecord, requester: ShareRpcActor) -> bool:
    """Whether one requester still holds access to one share this host publishes.

    The Relay admits a request before it reaches this host, so admission is a fact
    for the request that carried the input; input admitted earlier has to be
    re-checked, because the grant it relied on may have ended while it waited in
    the queue. The rule is the Relay's own admission rule: an open share admits the
    whole organization once its own ACL is empty, and every share admits the
    subjects its ACL names — by subject id or by canonical identity key.
    """
    if len(share["allowed_subject_ids"]) == 0:
        return share["access_mode"] == "open"
    requester_key = identity_key_of(
        IdentityTriple(
            requester["provider_id"],
            requester["tenant_id"],
            requester["subject_id"],
        )
    )
    return (
        requester["subject_id"] in share["allowed_subject_ids"]
        or requester_key in share["allowed_subject_ids"]
    )


def admission_narrowed(
    previous: ShareAccessStateFrame, next_state: ShareAccessStateFrame
) -> bool:
    """Whether one adopted frame can have ended access some viewer held under the previous one.

    The Relay admits the whole organization while the ACL is empty and the share is
    open; once either changes, only the named subjects remain. A subject the
    previous ACL named and the new one does not is a viewer whose grant ended.
    """
    was_open = (
        len(previous["allowed_subject_ids"]) == 0 and previous["access_mode"] == "open"
    )
    is_open = (
        len(next_state["allowed_subject_ids"]) == 0
        and next_state["access_mode"] == "open"
    )
    if was_open and not is_open:
        return True
    return any(
        subject not in next_state["allowed_subject_ids"]
        for subject in previous["allowed_subject_ids"]
    )


def identity_for_granted_subject(
    subject_id: str, owner_identity: IdentityActor | None
) -> IdentityTriple | None:
    """Read one granted subject as an identity, when the owner named a bare subject id."""
    parsed = identity_from_key(subject_id)
    if parsed is not None:
        return parsed
    if owner_identity is None:
        return None
    return IdentityTriple(
        owner_identity.provider_id, owner_identity.tenant_id, subject_id
    )


def access_summary_for_acl(
    share: OwnerShare,
    acl: list[str],
    deployment_allowed_subject_ids: list[str],
    owner_identity: IdentityActor | None,
) -> ShareAccessSummary:
    """Build the ACL summary a share carries for one stated set of subjects."""
    selected: dict[str, ShareAccessSelection] = {}
    access = share["access"]
    for person in access["selected"] if access is not None else []:
        if person["identity_key"] in acl:
            selected[person["identity_key"]] = person
    for key in acl:
        identity = identity_from_key(key)
        if identity is not None:
            selected[key] = {
                "provider_id": identity.provider_id,
                "tenant_id": identity.tenant_id,
                "subject_id": identity.subject_id,
                "identity_key": key,
            }
            continue
        if key in deployment_allowed_subject_ids:
            continue
        fallback = identity_for_granted_subject(key, owner_identity)
        if fallback is not None:
            fallback_key = identity_key_of(fallback)
            selected[fallback_key] = {
                "provider_id": fallback.provider_id,
                "tenant_id": fallback.tenant_id,
                "subject_id": fallback.subject_id,
                "identity_key": fallback_key,
            }
    return {
        "mode": share["access_mode"],
        "selected": list(selected.values()),
        "deployment_allowed_subject_ids": list(deployment_allowed_subject_ids),
        "share_allowed_subject_ids": list(acl),
        "broadened_by_deployment_subjects": any(
            subject in acl for subject in deployment_allowed_subject_ids
        ),
        "identity_key_acl": True,
    }


async def relay_requests(
    default_relay: str,
    share: OwnerShare,
    fetch_relay: RelayFetch,
    timeout: float,
) -> httpx.Response:
    """Ask one Relay what it currently states about one share."""
    relay_url = httpx.URL(
        f"{default_relay}/__liveshare/requests",
        params={"shareId": share["share_id"]},
    )
    try:
        return await fetch_relay(
            str(relay_url),
            {
                "headers": {"authorization": f"Bearer {share['gateway_token']}"},
                "timeout": timeout,
            },
        )
    except Exception:
        return httpx.Response(502, json={"error": "relay-unavailable"})


async def relay_authority_read(
    default_relay: str,
    share: OwnerShare,
    fetch_relay: RelayFetch,
    timeout: float,
) -> RelayAuthorityAnswer:
    """Read and classify one HTTP answer from a Relay."""
    try:
        response = await relay_requests(default_relay, share, fetch_relay, timeout)
        # Only "this Relay has no such share" states that the grant ended. A refused,
        # failed, or unreadable answer is an unavailable one: relay_requests already
        # turns a transport failure or its deadline into 502, so a local stall cannot
        # be mistaken for a revocation.
        if response.status_code in (404, 410):
            return RelayAuthorityAnswer(kind="missing")
        # The Relay decides a credential or a share it will not serve this host, and
        # repeating the read with this token reaches the same answer, so the share
        # serves no further viewer input.
        if response.status_code in (401, 403):
            return RelayAuthorityAnswer(kind="refused")
        if not 200 <= response.status_code < 300:
            return RelayAuthorityAnswer(kind="unavailable")
        data = response.json()
        if not is_record(data):
            return RelayAuthorityAnswer(kind="unavailable")
        access_state = parse_share_access_state({**data, "type": "share-access-state"})
        if access_state is None:
            return RelayAuthorityAnswer(kind="unavailable")
        return RelayAuthorityAnswer(kind="state", access_state=access_state)
    except Exception:
        return RelayAuthorityAnswer(kind="unavailable")


class RelayAuthority:
    """Reads and adopted states of the Relay's authority over this host's shares."""

    def __init__(self, deps: RelayAuthorityDeps) -> None:
        self._deps = deps
        self._relay_access: dict[str, ShareAccessStateFrame] = {}
        self._relay_generations: dict[str, int] = {}

    def _generation_of(self, share_id: str) -> int:
        return self._relay_generations.get(share_id, 0)

    def viewer_admitted(self, share_id: str, viewer: ShareRpcActor) -> bool:
        """Whether one Relay admission still stands for one viewer."""
        state = self._relay_access.get(share_id)
        return (
            not self._deps.disposed()
            and state is not None
            and not is_expired(state.get("expires_at"), self._deps.now())
            and requester_still_admitted(state, viewer)
        )

    def forget_relay_access(self, share_id: str) -> None:
        """Forget one share's held authority after the worker reconnected it."""
        self._relay_access.pop(share_id, None)
        self._deps.access_changed()

    def invalidate_relay_access(self, share_id: str, *, stop_turn: bool = True) -> None:
        """Fence off one share's held authority and release the work admitted against it.

        @param share_id - Share whose authority ended.
        @param stop_turn - Whether the turn this share started is stopped too; a
          withdrawn share is, a refused one is not, because the owner's own turn
          there keeps running.
        """
        self._relay_generations[share_id] = self._generation_of(share_id) + 1
        held_authority = self._relay_access.pop(share_id, None)
        share = self._deps.owner_shares.get(share_id)
        if stop_turn and (
            held_authority is not None
            or (share is not None and share["online"] is True)
        ):
            self._deps.cancel_share_turn(share_id, None)
            self._deps.cancel_child_turns(share_id, None)
        self._deps.viewer_read().close_share(share_id)
        self._deps.access_changed()

    def apply_relay_access(self, share_id: str, state: ShareAccessStateFrame) -> None:
        """Adopt one Relay's statement of a share's access.

        The frame is the authority for what a viewer receives, but only for what it
        states: the fork switch below is guarded, so a Relay older than that switch
        leaves the owner's own decision standing rather than silently narrowing the
        share.
        """
        if self._deps.disposed():
            return
        previous = self._relay_access.get(share_id)
        if previous is not None and previous["version"] >= state["version"]:
            return
        self._relay_access[share_id] = state
        share = self._deps.owner_shares.get(share_id)
        if share is None:
            return
        next_allows_fork = (
            state["allows_fork"] if "allows_fork" in state else share["allows_fork"]
        )
        next_share = cast(
            OwnerShare,
            {
                **{key: value for key, value in share.items() if key != "expires_at"},
                "access_mode": state["access_mode"],
                "allowed_subject_ids": list(state["allowed_subject_ids"]),
                "allows_fork": next_allows_fork,
                "access": access_summary_for_acl(
                    cast(
                        OwnerShare,
                        {**share, "access_mode": state["access_mode"]},
                    ),
                    state["allowed_subject_ids"],
                    self._deps.allowed_subject_ids,
                    self._deps.owner_identity,
                ),
                "revision": share["revision"] + 1,
                "expires_at": state.get("expires_at"),
            },
        )
        self._deps.owner_shares[share_id] = next_share
        self._deps.schedule_share_expiry(next_share)
        if previous is not None and (
            previous["session_mode"] != state["session_mode"]
            or previous.get("allows_fork") != next_allows_fork
            or previous["access_mode"] != state["access_mode"]
            or not same_string_set(
                previous["allowed_subject_ids"], state["allowed_subject_ids"]
            )
            or previous.get("expires_at") != state.get("expires_at")
        ):
            # End requests admitted against the superseded snapshot before any later
            # operation runs.
            if previous["session_mode"] == "write" and state["session_mode"] != "write":
                self._deps.viewer_read().cancel_pending_calls(share_id)
            self._deps.viewer_read().recheck_admission(share_id)
            for child in self._deps.forks.list_for_share(share_id):
                # A fork outlives a tier narrowing: the child runs under its own
                # read-only ceiling. It ends with the viewer's admission, or with the
                # switch that created it.
                if (
                    not self.viewer_admitted(share_id, child["creator"])
                    or state.get("allows_fork") is not True
                ):
                    self._deps.cancel_child_turns(share_id, child["creator"])
                    self._deps.viewer_read().close_viewer_streams(
                        share_id, child["creator"]
                    )
            # An admission that narrowed can have ended a viewer's grant: every source
            # Session's recorded turn origin decides, so a turn a viewer started is
            # stopped rather than left to keep driving the owner's machine, and the
            # owner's own turn keeps running. A tier narrowing alone ends no turn,
            # because every execution re-reads the share's current tier before writing.
            if admission_narrowed(previous, state):
                self._deps.cancel_share_turn(share_id, None)
            # The Session's sandbox follows its shares: a narrowed tier re-installs the
            # read-only layer, and a deadline that just passed releases it.
            for session_id in share["session_ids"]:
                self._deps.reconcile_source_access(session_id)
        self._deps.access_changed()

    async def read_relay_authority(self, share: OwnerShare) -> RelayAuthorityRead:
        """Read one share's authority from its Relay and adopt what it states."""
        generation = self._generation_of(share["share_id"])
        answer = await relay_authority_read(
            share["relay"],
            share,
            self._deps.relay_fetch or default_relay_fetch,
            self._deps.relay_timeout,
        )
        current = self._deps.owner_shares.get(share["share_id"])
        if (
            self._deps.disposed()
            or generation != self._generation_of(share["share_id"])
            or current is None
            or current["gateway_token"] != share["gateway_token"]
            or current["relay"] != share["relay"]
        ):
            return RelayAuthorityRead(ok=False)
        if answer.kind == "missing":
            self.invalidate_relay_access(share["share_id"])
            return RelayAuthorityRead(ok=False)
        # A refusal ends admission while the owner's turn keeps running: the Relay
        # would not serve this host for the share, so it admits no further viewer
        # input there. Calls and streams already open are released now, rather than
        # at their next poll against the snapshot this read dropped.
        if answer.kind == "refused":
            self.invalidate_relay_access(share["share_id"], stop_turn=False)
            for child in self._deps.forks.list_for_share(share["share_id"]):
                self._deps.viewer_read().close_viewer_streams(
                    share["share_id"], child["creator"]
                )
            return RelayAuthorityRead(ok=False)
        # An unavailable Relay read ends nothing here: the held statement stays, and
        # every viewer path that needs a fresh admission is refused by
        # refresh_relay_access until a read succeeds again.
        if answer.kind == "unavailable" or answer.access_state is None:
            return RelayAuthorityRead(ok=False)
        self.apply_relay_access(share["share_id"], answer.access_state)
        return RelayAuthorityRead(ok=True, access_state=answer.access_state)

    async def refresh_relay_access(self, share_id: str) -> None:
        """Refresh one share's authority at request ingress, raising when it cannot be read."""
        share = self._deps.owner_shares.get(share_id)
        if self._deps.disposed() or share is None:
            raise RelayAuthorityError("share-not-found")
        if not (await self.read_relay_authority(share)).ok:
            raise RelayAuthorityError("Relay access state is unavailable")

    def drivable_mode_of(self, share_id: str) -> ViewerSessionMode | None:
        """The tier this host may still drive one share with, or None when it may not.

        The deadline belongs to the grant: a share whose expiry has passed is not
        drivable even though its record still names a tier, so its turns read as
        unestablished exactly as a downgraded share's do.

        The answer is the narrower of two statements: what this host registered, and
        what the Relay reports for it. The Relay can lower a share — a deployment
        that does not write reports ``view`` for one — and must never raise what the
        owner chose, so a stored record narrowed after its last registration caps the
        Relay's wider answer.
        """
        share = self._deps.owner_shares.get(share_id)
        if (
            self._deps.disposed()
            or share is None
            or is_expired(share["expires_at"], self._deps.now())
        ):
            return None
        reported = self._relay_access.get(share_id)
        mode = reported.get("session_mode") if reported is not None else None
        if mode is None:
            return None
        return (
            "write" if mode == "write" and share["session_mode"] == "write" else "view"
        )


def create_relay_authority(deps: RelayAuthorityDeps) -> RelayAuthority:
    """Build the reader of the Relay's authority over this host's shares."""
    return RelayAuthority(deps)


__all__ = [
    "AdmissionRecord",
    "RelayAuthority",
    "RelayAuthorityAnswer",
    "RelayAuthorityDeps",
    "RelayAuthorityError",
    "RelayAuthorityRead",
    "access_summary_for_acl",
    "admission_narrowed",
    "create_relay_authority",
    "identity_for_granted_subject",
    "relay_authority_read",
    "relay_requests",
    "requester_still_admitted",
    "same_string_set",
]
