"""Behavioral equivalence with the pinned tunnel-protocol access-state parser."""

from __future__ import annotations

from typing import Any

from magirunes.experimental.liveshare_protocol import parse_share_access_state


def wire(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "type": "share-access-state",
        "version": 3,
        "accessMode": "open",
        "allowedSubjectIds": [],
        "sessionMode": "view",
    }
    base.update(overrides)
    return base


def test_parses_minimal_frame() -> None:
    frame = parse_share_access_state(wire())
    assert frame == {
        "type": "share-access-state",
        "version": 3,
        "access_mode": "open",
        "allowed_subject_ids": [],
        "session_mode": "view",
    }
    assert frame is not None
    assert "allows_fork" not in frame
    assert "expires_at" not in frame


def test_parses_optional_fields() -> None:
    frame = parse_share_access_state(
        wire(allowsFork=True, expiresAt="2026-01-01T00:00:00Z")
    )
    assert frame is not None
    assert frame["allows_fork"] is True
    assert frame["expires_at"] == "2026-01-01T00:00:00Z"


def test_accepts_allows_fork_false() -> None:
    frame = parse_share_access_state(wire(allowsFork=False))
    assert frame is not None
    assert frame["allows_fork"] is False


def test_copies_subject_ids() -> None:
    ids = ["a", "b"]
    frame = parse_share_access_state(wire(allowedSubjectIds=ids))
    assert frame is not None
    assert frame["allowed_subject_ids"] == ids
    assert frame["allowed_subject_ids"] is not ids


def test_rejects_non_record() -> None:
    for value in (None, 3, "x", []):
        assert parse_share_access_state(value) is None


def test_rejects_wrong_type() -> None:
    assert parse_share_access_state(wire(type="share-rpc")) is None


def test_rejects_bad_version() -> None:
    for version in (None, -1, 1.5, True, 2**53):
        assert parse_share_access_state(wire(version=version)) is None


def test_rejects_bad_access_mode() -> None:
    assert parse_share_access_state(wire(accessMode="owner")) is None


def test_rejects_bad_subject_ids() -> None:
    for ids in (None, "a", [1], [""], ["a", None]):
        assert parse_share_access_state(wire(allowedSubjectIds=ids)) is None


def test_rejects_bad_session_mode() -> None:
    assert parse_share_access_state(wire(sessionMode="owner")) is None


def test_rejects_bad_allows_fork() -> None:
    for value in (None, 1, "true"):
        assert parse_share_access_state(wire(allowsFork=value)) is None


def test_rejects_bad_expiry() -> None:
    for value in (None, 3, "not-a-time"):
        assert parse_share_access_state(wire(expiresAt=value)) is None
