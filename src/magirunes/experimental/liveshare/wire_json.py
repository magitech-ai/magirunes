# ruff: noqa: E501
"""JSON payload helpers shared by the owner's HTTP adapters and Relay reads.

Ports ``packages/experimental/liveshare/src/host/wire-json.ts``.
"""

from __future__ import annotations

import json
from typing import Any


def wire_json(value: Any, status: int) -> dict[str, Any]:
    """Answer one JSON payload with the content type the owner routes use."""
    return {
        "status": status,
        "headers": {"content-type": "application/json; charset=utf-8"},
        "body": json.dumps(value),
    }


def is_record(value: Any) -> bool:
    """Whether one value is a plain record, the only object shape wire payloads may take."""
    return isinstance(value, dict) and not isinstance(value, list)


async def read_json_body(request: Any) -> Any:
    """Read one JSON request body.

    Returns the parsed body, or None when the body is absent or malformed.
    """
    try:
        body = await request.json()
        return body
    except Exception:
        return None


__all__ = ["is_record", "json", "read_json_body"]
