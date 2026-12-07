"""Viewer read model: context answer projected into render-ready page state."""

from __future__ import annotations

from typing import Any

from magirunes.experimental.liveshare import read_viewer_state


def base_context(**capabilities: Any) -> dict[str, Any]:
    return {"capabilities": dict(capabilities)}


def test_unreadable_context_is_view_and_unconfirmed() -> None:
    for context in (None, 3, "x", [], {}):
        state = read_viewer_state(context)
        assert state["mode"] == "view"
        assert state["unconfirmed"] is True
        assert state["forkAllowed"] is False


def test_granted_write_tier() -> None:
    state = read_viewer_state(base_context(sessionMode="write"))
    assert state["mode"] == "write"
    assert state["unconfirmed"] is False


def test_fork_switch() -> None:
    state = read_viewer_state(base_context(sessionMode="view", fork={"allowed": True}))
    assert state["forkAllowed"] is True
    state = read_viewer_state(base_context(sessionMode="view", fork={"allowed": False}))
    assert state["forkAllowed"] is False
    # A malformed fork field never grants forking.
    state = read_viewer_state(base_context(sessionMode="view", fork="yes"))
    assert state["forkAllowed"] is False


def test_reason_propagates() -> None:
    state = read_viewer_state(
        base_context(sessionMode="view", sessionModeReason="share-stopped")
    )
    assert state["reason"] == "share-stopped"
    # No reason key when none was reported.
    assert "reason" not in read_viewer_state(base_context(sessionMode="view"))


def test_display_facts() -> None:
    context = base_context(sessionMode="view")
    context["ownerDisplayName"] = "Alice"
    context["ownerSubjectId"] = "owner-1"
    context["dshVersion"] = "1.2.3"
    context["viewer"] = {"subjectId": "v-1", "displayName": "Bob"}
    state = read_viewer_state(context)
    assert state["owner"] == "Alice"
    assert state["ownerSubjectId"] == "owner-1"
    assert state["dshVersion"] == "1.2.3"
    assert state["viewerSubjectId"] == "v-1"
    assert state["viewerDisplayName"] == "Bob"


def test_empty_strings_are_dropped() -> None:
    context = base_context(sessionMode="view")
    context["ownerDisplayName"] = ""
    context["viewer"] = {"subjectId": "", "displayName": ""}
    state = read_viewer_state(context)
    assert "owner" not in state
    assert "viewerSubjectId" not in state
    assert "viewerDisplayName" not in state


def test_owner_falls_back_to_capabilities() -> None:
    context = base_context(sessionMode="view", ownerDisplayName="Carol")
    state = read_viewer_state(context)
    assert state["owner"] == "Carol"


def test_share_facts_are_merged() -> None:
    share = {
        "shareId": "s1",
        "sessionIds": ["a", "b"],
        "sessionTitle": "Title",
        "online": True,
    }
    state = read_viewer_state(base_context(sessionMode="view"), share)
    assert state["shareId"] == "s1"
    assert state["sessionIds"] == ["a", "b"]
    assert state["sessionTitle"] == "Title"
    assert state["online"] is True


def test_share_facts_optional() -> None:
    state = read_viewer_state(base_context(sessionMode="view"))
    assert "shareId" not in state
    assert "sessionIds" not in state


def test_tier_never_exceeds_grant() -> None:
    # An unknown mode stays view; a fork-readonly legacy value reads view.
    assert read_viewer_state(base_context(sessionMode="owner"))["mode"] == "view"
    assert (
        read_viewer_state(base_context(sessionMode="fork-readonly"))["mode"] == "view"
    )
