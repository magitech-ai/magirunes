"""Behavior of the values the relay owns about a share."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from magirunes.experimental.liveshare.viewer_capabilities import (
    read_viewer_capabilities,
)
from magirunes.experimental.liveshare_protocol import IdentityTriple, identity_key_of
from magirunes.experimental.liveshare_relay.types import (
    RelayError,
    ShareRecord,
    access_state_of,
    drivable_mode,
    gateway_token_hash,
    new_gateway_token,
    parse_iso,
    public_share_of,
    share_expired,
    validate_share_fields,
    viewer_admitted,
    viewer_context_of,
)


def viewer() -> IdentityTriple:
    return IdentityTriple("prov", "tenant", "sub")


def share(**overrides: Any) -> ShareRecord:
    base: dict[str, Any] = {
        "share_id": "share-1",
        "owner_key": identity_key_of(viewer()),
        "session_ids": ["session-1"],
        "session_title": "Title",
        "relay": "https://relay.example",
        "gateway_token_hash": "hash",
        "access_mode": "open",
        "allowed_subject_ids": [],
        "session_mode": "view",
        "allows_fork": False,
        "expires_at": None,
        "revision": 1,
        "created_at": "2026-01-01T00:00:00Z",
    }
    base.update(overrides)
    return base  # type: ignore[return-value]


def test_defaults_are_view_only_and_fork_off() -> None:
    fields = validate_share_fields(
        {"session_title": "T", "session_ids": ["s"]}, creating=True
    )
    assert fields == {
        "session_title": "T",
        "session_ids": ["s"],
        "access_mode": "open",
        "allowed_subject_ids": [],
        "session_mode": "view",
        "allows_fork": False,
        "expires_at": None,
    }


def test_update_fields_are_sparse() -> None:
    assert validate_share_fields({}, creating=False) == {}
    assert validate_share_fields(
        {"session_mode": "write", "allows_fork": True}, creating=False
    ) == {"session_mode": "write", "allows_fork": True}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"session_title": "", "session_ids": ["s"]},
        {"session_title": 3, "session_ids": ["s"]},
        {"session_title": "T", "session_ids": []},
        {"session_title": "T", "session_ids": "s"},
        {"session_title": "T", "session_ids": ["s", ""]},
        {"session_title": "T", "session_ids": ["s"], "access_mode": "owner"},
        {"session_title": "T", "session_ids": ["s"], "allowed_subject_ids": "x"},
        {"session_title": "T", "session_ids": ["s"], "allowed_subject_ids": [""]},
        {"session_title": "T", "session_ids": ["s"], "session_mode": "owner"},
        {"session_title": "T", "session_ids": ["s"], "allows_fork": "yes"},
        {"session_title": "T", "session_ids": ["s"], "expires_at": "not-a-time"},
    ],
)
def test_invalid_owner_fields_are_refused(body: dict[str, Any]) -> None:
    with pytest.raises(RelayError) as raised:
        validate_share_fields(body, creating=True)
    assert raised.value.code == "invalid-share"
    assert raised.value.status == 400


def test_invalid_update_field_is_refused() -> None:
    with pytest.raises(RelayError):
        validate_share_fields({"session_ids": []}, creating=False)


def test_viewer_admission() -> None:
    assert viewer_admitted(share(), viewer()) is True
    assert viewer_admitted(share(access_mode="selected"), viewer()) is False
    assert (
        viewer_admitted(
            share(access_mode="selected", allowed_subject_ids=["sub"]), viewer()
        )
        is True
    )
    key = identity_key_of(viewer())
    assert (
        viewer_admitted(
            share(access_mode="selected", allowed_subject_ids=[key]), viewer()
        )
        is True
    )
    assert (
        viewer_admitted(
            share(access_mode="selected", allowed_subject_ids=["other"]), viewer()
        )
        is False
    )
    assert viewer_admitted(share(expires_at="2020-01-01T00:00:00Z"), viewer()) is False


def test_expiry_parsing() -> None:
    assert parse_iso(None) is None
    assert parse_iso("") is None
    assert parse_iso(3) is None
    assert parse_iso("not-a-time") is None
    assert parse_iso("2020-01-01T00:00:00") == datetime(2020, 1, 1, tzinfo=UTC)
    assert parse_iso("2020-01-01T00:00:00Z") == datetime(2020, 1, 1, tzinfo=UTC)


def test_share_expired() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert share_expired(share(), now) is False
    assert share_expired(share(expires_at="not-a-time"), now) is False
    assert share_expired(share(expires_at="2020-01-01T00:00:00Z"), now) is True
    assert share_expired(share(expires_at="2099-01-01T00:00:00Z"), now) is False


def test_projection_never_leaks_the_gateway_token() -> None:
    state = access_state_of(share(revision=7, allows_fork=True))
    assert state["version"] == 7
    assert state["accessMode"] == "open"
    assert state["allowedSubjectIds"] == []
    assert state["sessionMode"] == "view"
    assert state["allowsFork"] is True
    assert "expiresAt" not in state
    assert "gatewayTokenHash" not in state
    with_expiry = access_state_of(share(expires_at="2030-01-01T00:00:00Z"))
    assert with_expiry["expiresAt"] == "2030-01-01T00:00:00Z"
    public = public_share_of(share(session_ids=["a", "b"]))
    assert public["sessionIds"] == ["a", "b"]
    assert public["sessionMode"] == "view"
    assert "gateway_token_hash" not in public
    assert "owner_key" not in public
    assert public_share_of(share(session_mode="write"))["sessionMode"] == "write"


def test_drivable_mode() -> None:
    assert drivable_mode(share(session_mode="view")) == "view"
    assert drivable_mode(share(session_mode="write")) == "write"


def test_gateway_tokens() -> None:
    token = new_gateway_token()
    assert len(token) >= 32
    assert token != new_gateway_token()
    assert gateway_token_hash(token) == gateway_token_hash(token)
    assert gateway_token_hash(token) != gateway_token_hash("other")


def test_viewer_context_round_trips_through_capabilities_reader() -> None:
    context = viewer_context_of(share(session_mode="write", allows_fork=True))
    assert context["shareId"] == "share-1"
    assert context["sessionTitle"] == "Title"
    assert context["capabilities"]["fork"] == {"allowed": True}
    capabilities = read_viewer_capabilities(context)
    assert capabilities["mode"] == "write"
    # The drivable tier caps a view share.
    view_context = viewer_context_of(share(session_mode="view"))
    assert read_viewer_capabilities(view_context)["mode"] == "view"


def test_viewer_context_never_exposes_credentials() -> None:
    context = viewer_context_of(share())
    assert "gateway_token_hash" not in context
    assert "gatewayToken" not in context


def test_relay_error() -> None:
    error = RelayError("code", "message", 409)
    assert str(error) == "message"
    assert (error.code, error.message, error.status) == ("code", "message", 409)
