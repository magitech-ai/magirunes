"""Read budgets and the stream-value projector."""

from __future__ import annotations

from magirunes.experimental.liveshare_protocol import (
    STREAM_BATCH_MAX,
    STREAM_BATCH_WINDOW_MS,
    STREAM_POLL_HOLD_MS,
    STREAM_POLL_SLACK_MS,
    VIEWER_READ_TIMEOUT_MS,
    normalize_stream_value,
)


def test_budget_ordering() -> None:
    # The owner's hold is the shortest; the page's budget exceeds every inner hop.
    assert STREAM_BATCH_WINDOW_MS < STREAM_POLL_HOLD_MS
    assert STREAM_POLL_HOLD_MS < VIEWER_READ_TIMEOUT_MS
    assert STREAM_BATCH_MAX == 64
    assert STREAM_POLL_SLACK_MS == 2_000


def test_non_record_is_empty() -> None:
    for value in (None, 3, "x", []):
        assert normalize_stream_value(value) == {}


def test_values_list_wins() -> None:
    assert normalize_stream_value({"values": [1, 2], "value": 9}) == {"values": [1, 2]}


def test_single_value() -> None:
    assert normalize_stream_value({"value": {"a": 1}}) == {"value": {"a": 1}}


def test_end_and_pending_flags() -> None:
    assert normalize_stream_value({"end": True}) == {"end": True}
    assert normalize_stream_value({"pending": True}) == {"pending": True}
    # Only literal True counts; truthy non-booleans are dropped.
    assert normalize_stream_value({"end": 1, "pending": "yes"}) == {}


def test_failure_requires_code() -> None:
    assert normalize_stream_value(
        {"failure": {"code": "boom", "message": "bad", "details": {"x": 1}}}
    ) == {"failure": {"code": "boom", "message": "bad", "details": {"x": 1}}}
    # Missing/empty code drops the failure; message/details default.
    assert normalize_stream_value({"failure": {"code": ""}}) == {}
    assert normalize_stream_value({"failure": {"code": "x"}}) == {
        "failure": {"code": "x", "message": "", "details": {}}
    }
    assert normalize_stream_value({"failure": "nope"}) == {}


def test_empty_record() -> None:
    assert normalize_stream_value({}) == {}
