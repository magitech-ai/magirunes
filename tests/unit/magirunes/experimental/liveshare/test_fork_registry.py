"""Behavioral equivalence with the pinned fork registry."""

from __future__ import annotations

from typing import Any

from magirunes.experimental.liveshare.fork_policy import READ_ONLY_FORK_CEILING
from magirunes.experimental.liveshare.fork_registry import ForkRegistry


def actor(**overrides: Any) -> dict[str, str]:
    base: dict[str, str] = {
        "provider_id": "prov",
        "tenant_id": "tenant",
        "subject_id": "sub",
    }
    base.update(overrides)
    return base


def make_record(
    child: str = "child-1",
    share: str = "share-1",
    revoked_at: str | None = None,
    creator: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "child_session_id": child,
        "share_id": share,
        "source_session_id": "session-1",
        "boundary": 0,
        "creator": creator or actor(),
        "created_at": "2026-01-01T00:00:00Z",
        "revoked_at": revoked_at,
    }


async def test_record_and_query() -> None:
    registry = ForkRegistry()
    assert registry.operation_of("k") is None
    assert registry.find("child-1") is None
    record = make_record()
    await registry.record(record)
    assert registry.find("child-1") is record
    assert registry.records == {"child-1": record}
    assert registry.list_for_share("share-1") == [record]
    assert registry.list_for_share("other") == []
    assert registry.list_for_creator(actor()) == [record]
    assert registry.list_for_creator(actor(subject_id="other")) == []
    # Recording the same child again is idempotent.
    await registry.record(make_record())
    assert len(registry.records) == 1


async def test_operations() -> None:
    registry = ForkRegistry()
    await registry.reserve_operation("k", 4)
    assert registry.operation_of("k") == {
        "key": "k",
        "child_session_id": "",
        "boundary": 4,
        "ready": False,
        "status": 0,
        "body": None,
    }
    await registry.reserve_operation("k", 9)
    assert registry.operation_of("k")["boundary"] == 4
    operation = {
        "key": "k",
        "child_session_id": "child-1",
        "boundary": 4,
        "ready": True,
        "status": 200,
        "body": {"ok": True},
    }
    await registry.record_operation(operation)  # type: ignore[arg-type]
    assert registry.operation_of("k") is operation
    assert registry.operations == {"k": operation}


async def test_allows_prompt() -> None:
    registry = ForkRegistry()
    assert registry.allows_prompt("missing", actor())["code"] == "fork-unknown-child"
    await registry.record(make_record())
    assert (
        registry.allows_prompt("child-1", actor(subject_id="other"))["code"]
        == "fork-viewer-mismatch"
    )
    assert (
        registry.allows_prompt("child-1", actor())["code"] == "fork-ceiling-uninstalled"
    )
    assert registry.install_enforcement("child-1", READ_ONLY_FORK_CEILING) is True
    assert registry.allows_prompt("child-1", actor()) == {"ok": True}
    assert registry.enforced_ceiling("child-1") == READ_ONLY_FORK_CEILING
    assert registry.enforcement_installed("child-1") is True
    registry.release_enforcement("child-1")
    assert registry.enforced_ceiling("child-1") is None
    assert registry.enforcement_installed("child-1") is False
    assert (
        registry.allows_prompt("child-1", actor())["code"] == "fork-ceiling-uninstalled"
    )


async def test_enforcement_of_unknown_child() -> None:
    registry = ForkRegistry()
    assert registry.install_enforcement("missing", READ_ONLY_FORK_CEILING) is False
    assert registry.enforced_ceiling("missing") is None
    assert registry.enforcement_installed("missing") is False
    registry.release_enforcement("missing")


async def test_revoked_child_loses_enforcement() -> None:
    registry = ForkRegistry()
    await registry.record(make_record())
    registry.install_enforcement("child-1", READ_ONLY_FORK_CEILING)
    await registry.revoke_share("share-1", "2026-01-02T00:00:00Z")
    assert registry.find("child-1")["revoked_at"] == "2026-01-02T00:00:00Z"
    assert registry.allows_prompt("child-1", actor())["code"] == "fork-source-revoked"
    assert registry.enforcement_installed("child-1") is False
    assert registry.enforced_ceiling("child-1") is None
    # A repeated withdrawal leaves the recorded time alone.
    await registry.revoke_share("share-1", "2026-01-03T00:00:00Z")
    assert registry.find("child-1")["revoked_at"] == "2026-01-02T00:00:00Z"


async def test_revoke_without_children_then_new_child() -> None:
    registry = ForkRegistry()
    await registry.revoke_share("share-1", "t1")
    await registry.revoke_share("share-1", "t2")
    # A new child of a withdrawn share does not inherit the withdrawal.
    await registry.record(make_record())
    assert registry.find("child-1")["revoked_at"] is None
    await registry.revoke_share("share-1", "t3")
    assert registry.find("child-1")["revoked_at"] == "t3"
    # A child of another share is never touched by this share's withdrawal.
    await registry.record(make_record(child="child-2", share="share-2"))
    await registry.revoke_share("share-1", "t4")
    assert registry.find("child-2")["revoked_at"] is None
