"""Behavioral equivalence with pinned dsh fork-policy.ts tests."""

from __future__ import annotations

from magirunes.experimental.liveshare.fork_policy import (
    READ_ONLY_FORK_CEILING,
    WRITE_FORK_CEILING,
    ForkRequest,
    ForkShareState,
    decide_fork,
    is_expired,
    mode_allows_session_write,
    parse_session_mode,
)

NOW = 1_700_000_000_000  # 2023-11-14T22:13:20Z


def make_share(
    share_id: str = "share-1",
    *,
    session_mode: str = "view",
    allows_fork: bool = False,
    stopped: bool = False,
    expires_at: str | None = None,
    session_ids: list[str] | None = None,
    viewer_admitted: bool = True,
) -> ForkShareState:
    return {
        "share_id": share_id,
        "session_ids": session_ids or ["session-1"],
        "session_mode": session_mode,
        "access_mode": "open",
        "link": "https://relay.example/share-1",
        "relay": "https://relay.example",
        "gateway_token": "token-1",
        "allowed_subject_ids": [],
        "revision": 1,
        "created_at": "2023-11-01T00:00:00Z",
        "allows_fork": allows_fork,
        "viewer_plugins": None,
        "viewer_plugin_access": None,
        "online": True,
        "stopped": stopped,
        "expires_at": expires_at,
        "viewer_admitted": viewer_admitted,
    }


def make_request(
    share_id: str = "share-1",
    source_session_id: str = "session-1",
    at_seq: int | None = None,
    request_key: str = "key-1",
) -> ForkRequest:
    return {
        "share_id": share_id,
        "source_session_id": source_session_id,
        "at_seq": at_seq,
        "request_key": request_key,
    }


def test_mode_allows_session_write() -> None:
    assert mode_allows_session_write("view") is False
    assert mode_allows_session_write("write") is True


def test_parse_session_mode() -> None:
    assert parse_session_mode("view") == "view"
    assert parse_session_mode("write") == "write"
    assert parse_session_mode("bogus") is None
    assert parse_session_mode(None) is None


def test_decide_fork_share_not_found() -> None:
    result = decide_fork(None, make_request(), NOW)
    assert result["ok"] is False
    assert result["code"] == "share-not-found"


def test_decide_fork_share_stopped() -> None:
    result = decide_fork(make_share(stopped=True), make_request(), NOW)
    assert result["ok"] is False
    assert result["code"] == "share-stopped"


def test_decide_fork_share_expired() -> None:
    result = decide_fork(
        make_share(expires_at="2020-01-01T00:00:00Z"),
        make_request(),
        NOW,
    )
    assert result["ok"] is False
    assert result["code"] == "share-expired"


def test_decide_fork_fork_not_permitted() -> None:
    result = decide_fork(make_share(allows_fork=False), make_request(), NOW)
    assert result["ok"] is False
    assert result["code"] == "fork-not-permitted"


def test_decide_fork_viewer_not_authorized() -> None:
    result = decide_fork(
        make_share(allows_fork=True, viewer_admitted=False),
        make_request(),
        NOW,
    )
    assert result["ok"] is False
    assert result["code"] == "viewer-not-authorized"


def test_decide_fork_source_session_mismatch() -> None:
    result = decide_fork(
        make_share(allows_fork=True),
        make_request(source_session_id="session-2"),
        NOW,
    )
    assert result["ok"] is False
    assert result["code"] == "source-session-mismatch"


def test_decide_fork_allowed() -> None:
    result = decide_fork(
        make_share(allows_fork=True),
        make_request(),
        NOW,
    )
    assert result["ok"] is True
    assert result["boundary"] == 0
    assert result["request_key"] == "key-1"
    assert result["ceiling"]["read_only"] is True


def test_is_expired() -> None:
    assert is_expired(None, NOW) is False
    assert is_expired("2020-01-01T00:00:00Z", NOW) is True
    assert is_expired("2099-01-01T00:00:00Z", NOW) is False
    # An unparseable deadline states no expiry; a bare ISO time reads as UTC.
    assert is_expired("not-a-time", NOW) is False
    assert is_expired("2020-01-01T00:00:00", NOW) is True
    assert is_expired("2099-01-01T00:00:00", NOW) is False


def test_read_only_ceiling_blocks_writes() -> None:
    ceiling = READ_ONLY_FORK_CEILING
    assert "write" not in ceiling["allowed_tools"]
    assert "edit" not in ceiling["allowed_tools"]
    assert "bash" in ceiling["denied_capabilities"]


def test_write_ceiling_allows_write_edit() -> None:
    ceiling = WRITE_FORK_CEILING
    assert "write" in ceiling["allowed_tools"]
    assert "edit" in ceiling["allowed_tools"]
    assert "bash" in ceiling["denied_capabilities"]
