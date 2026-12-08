"""Behavioral equivalence with the pinned viewer-channel parser."""

from __future__ import annotations

from magirunes.experimental.liveshare_protocol import (
    LIVESHARE_VIEWER_GLOBAL,
    VIEWER_READ_ONLY_CODE,
    parse_viewer_request,
    viewer_read_only_answer,
    viewer_request_target,
)


def test_call_request() -> None:
    assert parse_viewer_request(
        {"op": "call", "path": "/api/session/page", "body": {"x": 1}}
    ) == {"op": "call", "path": "/api/session/page", "body": {"x": 1}}
    # Path must be absolute; body must be present.
    assert parse_viewer_request({"op": "call", "path": "api", "body": 1}) is None
    assert parse_viewer_request({"op": "call", "path": "/api"}) is None


def test_stream_open_request() -> None:
    assert parse_viewer_request(
        {
            "op": "stream-open",
            "id": 3,
            "endpoint": "session/events",
            "payload": {"a": 1},
        }
    ) == {
        "op": "stream-open",
        "id": 3,
        "endpoint": "session/events",
        "payload": {"a": 1},
    }
    assert (
        parse_viewer_request(
            {"op": "stream-open", "id": 0, "endpoint": "e", "payload": 1}
        )
        is None
    )
    assert (
        parse_viewer_request(
            {"op": "stream-open", "id": 3, "endpoint": "", "payload": 1}
        )
        is None
    )
    assert parse_viewer_request({"op": "stream-open", "id": 3, "endpoint": "e"}) is None
    assert (
        parse_viewer_request(
            {"op": "stream-open", "id": True, "endpoint": "e", "payload": 1}
        )
        is None
    )


def test_stream_next_and_cancel() -> None:
    assert parse_viewer_request({"op": "stream-next", "id": 5}) == {
        "op": "stream-next",
        "id": 5,
    }
    assert parse_viewer_request({"op": "stream-cancel", "id": 5}) == {
        "op": "stream-cancel",
        "id": 5,
    }
    assert parse_viewer_request({"op": "stream-next", "id": 0}) is None
    assert parse_viewer_request({"op": "stream-cancel", "id": -1}) is None
    assert parse_viewer_request({"op": "stream-next"}) is None


def test_asset_request() -> None:
    assert parse_viewer_request({"op": "asset", "path": "index.html"}) == {
        "op": "asset",
        "path": "index.html",
    }
    assert parse_viewer_request({"op": "asset", "path": 3}) is None
    assert parse_viewer_request({"op": "asset"}) is None


def test_unknown_and_non_record() -> None:
    assert parse_viewer_request({"op": "nope"}) is None
    assert parse_viewer_request({}) is None
    for value in (None, 3, "x", []):
        assert parse_viewer_request(value) is None


def test_read_only_answer() -> None:
    answer = viewer_read_only_answer("session/prompt")
    assert answer["status"] == 403
    assert answer["body"]["ok"] is False
    assert answer["body"]["error"]["code"] == VIEWER_READ_ONLY_CODE
    assert "session/prompt" in answer["body"]["error"]["message"]


def test_viewer_request_target() -> None:
    # Unary envelope carrying payload.
    assert viewer_request_target({"payload": {"sessionId": "s"}}) == {"sessionId": "s"}
    # Stream payload whose args.request holds it.
    assert viewer_request_target({"args": {"request": {"sessionId": "s2"}}}) == {
        "sessionId": "s2"
    }
    # Envelope with payload.args.request.
    assert viewer_request_target(
        {"payload": {"args": {"request": {"sessionId": "s3"}}}}
    ) == {"sessionId": "s3"}
    # No request object.
    assert viewer_request_target({"a": 1}) == {"a": 1}
    assert viewer_request_target(None) is None
    assert viewer_request_target([]) is None


def test_constants() -> None:
    assert LIVESHARE_VIEWER_GLOBAL == "__MAGI_LIVESHARE_VIEWER__"
    assert VIEWER_READ_ONLY_CODE == "liveshare/read-only"


def test_rejects_unsafe_ints() -> None:
    big = 2**53
    assert parse_viewer_request({"op": "stream-next", "id": big}) is None
    assert (
        parse_viewer_request(
            {"op": "stream-open", "id": big, "endpoint": "e", "payload": 1}
        )
        is None
    )
