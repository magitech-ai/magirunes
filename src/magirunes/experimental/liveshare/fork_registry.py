# ruff: noqa: E501
"""Durable record of child sessions a fork created, under either share tier.

Ports ``packages/experimental/liveshare/src/host/fork-registry.ts``.

The registry is what makes a fork isolatable: it knows which share and which
viewer produced a child, so a viewer's list shows only its own children, a
revoked share stops its children, and a child's prompt can be refused for a
reason the Host can name. It also holds the ceiling the child runs under,
and refuses every prompt until that ceiling is installed and verified.

The Python port keeps every mutation in memory. This is deliberate: the
registry is not a mounted component (there is no manifest entry for it) and is
not yet wired into a live host, so the default posture is ephemeral and
explicitly labelled as such. Each source of truth is constructed in the test or
host and passed to the authority under test. A deployment that needs durable
fork records can persist to disk with read-modify-write under a cross-process
lock.
"""

from __future__ import annotations

from typing import Literal, TypedDict

from magirunes.experimental.liveshare.fork_policy import ForkCeiling
from magirunes.experimental.liveshare_protocol import ShareRpcActor


class ForkCreator(ShareRpcActor):
    """Trusted creator identity of one child session."""


class ForkRecord(TypedDict):
    """One recorded child session and where it came from."""

    child_session_id: str
    # Share that authorized the fork.
    share_id: str
    # Session the child was forked from; the source is never modified.
    source_session_id: str
    # Completed prefix the child started from.
    boundary: int
    creator: ForkCreator
    created_at: str
    # Set when the source share stopped, expired, or was revoked; the child is kept, not deleted.
    revoked_at: str | None


# Why one child session may not run a prompt.
ForkPromptRefusal = Literal[
    "fork-unknown-child",
    "fork-viewer-mismatch",
    "fork-source-revoked",
    "fork-ceiling-uninstalled",
    "fork-prepare-failed",
]


class ForkPromptDecision(TypedDict, total=False):
    """Whether one child session may accept a prompt."""

    ok: bool
    code: ForkPromptRefusal
    message: str


class ForkOperation(TypedDict):
    """One logical fork request this host already served, so a retry resolves to its child."""

    key: str
    # Child this request produced; empty while the request is only reserved.
    child_session_id: str
    # Boundary the request named, which a retry of the same identity must repeat.
    boundary: int
    # Whether the child was left ready to be driven.
    ready: bool
    # The owner's own answer, replayed verbatim so a retry reports the child it already created.
    status: int
    body: object


class ForkRegistry:
    """Child-session registry with owner-only state and a default-deny prompt gate.

    Every mutation is kept in memory. For probes, this is sufficient: each
    source of truth is constructed in the test and passed to the authority
    under test. A production deployment would persist to disk with
    read-modify-write under a cross-process lock.
    """

    def __init__(self) -> None:
        self._records: dict[str, ForkRecord] = {}
        self._operations: dict[str, ForkOperation] = {}
        self._withdrawn_shares: dict[str, str] = {}
        self._enforced: dict[str, ForkCeiling] = {}

    @property
    def operations(self) -> dict[str, ForkOperation]:
        return self._operations

    @property
    def records(self) -> dict[str, ForkRecord]:
        return self._records

    # -- Query -----------------------------------------------------------

    def operation_of(self, key: str) -> ForkOperation | None:
        """The child one logical fork request already produced."""
        return self._operations.get(key)

    def find(self, child_session_id: str) -> ForkRecord | None:
        """Find one child session."""
        return self._records.get(child_session_id)

    def list_for_creator(self, creator: ForkCreator) -> list[ForkRecord]:
        """Children one viewer created, which is what the viewer's own list may show."""
        return [
            record
            for record in self._records.values()
            if self._same_creator(record["creator"], creator)
        ]

    def list_for_share(self, share_id: str) -> list[ForkRecord]:
        """Children one share produced, for the source owner's view."""
        return [
            record
            for record in self._records.values()
            if record["share_id"] == share_id
        ]

    @staticmethod
    def _same_creator(left: ForkCreator, right: ForkCreator) -> bool:
        return (
            left["provider_id"] == right["provider_id"]
            and left["tenant_id"] == right["tenant_id"]
            and left["subject_id"] == right["subject_id"]
        )

    def allows_prompt(
        self, child_session_id: str, viewer: ForkCreator
    ) -> ForkPromptDecision:
        """Decide whether one child session may accept a prompt."""
        record = self._records.get(child_session_id)
        if record is None:
            return {
                "ok": False,
                "code": "fork-unknown-child",
                "message": "this session is not a fork of a share",
            }
        if not self._same_creator(record["creator"], viewer):
            return {
                "ok": False,
                "code": "fork-viewer-mismatch",
                "message": "this fork belongs to another viewer",
            }
        if record["revoked_at"] is not None:
            return {
                "ok": False,
                "code": "fork-source-revoked",
                "message": "the share this fork came from is no longer active",
            }
        if not self.enforcement_installed(child_session_id):
            return {
                "ok": False,
                "code": "fork-ceiling-uninstalled",
                "message": "read-only execution limits are not installed on this host",
            }
        return {"ok": True}

    def enforced_ceiling(self, child_session_id: str) -> ForkCeiling | None:
        """Ceiling installed for one child, for the caller that has to apply it."""
        if not self.enforcement_installed(child_session_id):
            return None
        return self._enforced.get(child_session_id)

    def enforcement_installed(self, child_session_id: str) -> bool:
        """Whether one child's own execution limit is installed."""
        record = self._records.get(child_session_id)
        if record is None or record["revoked_at"] is not None:
            return False
        return child_session_id in self._enforced

    # -- Mutation -----------------------------------------------------------

    def install_enforcement(self, child_session_id: str, ceiling: ForkCeiling) -> bool:
        """Record that one child's own execution limit is installed.

        The caller registers that child's scoped guard first and calls this only
        after it returns, so the record states a fact about the child rather than
        an intention about the host.
        """
        if child_session_id not in self._records:
            return False
        self._enforced[child_session_id] = ceiling
        return True

    def release_enforcement(self, child_session_id: str) -> None:
        """Record that one child's guard is gone, so its prompts are refused again."""
        self._enforced.pop(child_session_id, None)

    async def record(self, record: ForkRecord) -> None:
        """Record one child session, replacing an identical previous record."""
        # A new child of a share this process withdrew exists after that withdrawal,
        # so it does not inherit it; the dropped marker also lets a later withdrawal
        # of the share name this child.
        if record["child_session_id"] not in self._records:
            self._withdrawn_shares.pop(record["share_id"], None)
        self._records[record["child_session_id"]] = record

    async def record_operation(self, operation: ForkOperation) -> None:
        """Record that one operation already served, so a retry resolves to its child."""
        self._operations[operation["key"]] = operation

    async def reserve_operation(self, key: str, boundary: int) -> None:
        """Bind one logical request to the boundary it named, before any child exists."""
        if key in self._operations:
            return
        self._operations[key] = {
            "key": key,
            "child_session_id": "",
            "boundary": boundary,
            "ready": False,
            "status": 0,
            "body": None,
        }

    async def revoke_share(self, share_id: str, now: str) -> None:
        """Mark every child of one share revoked without deleting it."""
        changed = False
        for record in self._records.values():
            if record["share_id"] != share_id or record["revoked_at"] is not None:
                continue
            record["revoked_at"] = now
            changed = True
        # The first withdrawal is recorded even when this instance knows no child of
        # that share yet; repeating it adds nothing once it is recorded.
        if not changed and share_id in self._withdrawn_shares:
            return
        self._withdrawn_shares[share_id] = now


__all__ = [
    "ForkCreator",
    "ForkOperation",
    "ForkPromptDecision",
    "ForkPromptRefusal",
    "ForkRecord",
    "ForkRegistry",
]
