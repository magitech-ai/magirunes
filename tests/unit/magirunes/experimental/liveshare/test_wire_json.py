"""Wire JSON helpers shared by the owner's HTTP adapters and Relay reads."""

from __future__ import annotations

import json
from typing import Any

from magirunes.experimental.liveshare.wire_json import (
    is_record,
    read_json_body,
    wire_json,
)


def test_wire_json() -> None:
    answer = wire_json({"ok": True}, 201)
    assert answer["status"] == 201
    assert answer["headers"]["content-type"] == "application/json; charset=utf-8"
    assert json.loads(answer["body"]) == {"ok": True}


def test_is_record() -> None:
    assert is_record({}) is True
    assert is_record({"a": 1}) is True
    assert is_record([]) is False
    assert is_record(None) is False
    assert is_record("x") is False


async def test_read_json_body() -> None:
    class Request:
        def __init__(self, value: Any = None, error: Exception | None = None) -> None:
            self._value = value
            self._error = error

        async def json(self) -> Any:
            if self._error is not None:
                raise self._error
            return self._value

    assert await read_json_body(Request(value={"a": 1})) == {"a": 1}
    assert await read_json_body(Request(error=ValueError("bad"))) is None
