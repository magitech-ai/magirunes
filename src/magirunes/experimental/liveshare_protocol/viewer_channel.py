# ruff: noqa: E501
"""Viewer read channel: the requests a viewer sends through the Relay to its owner.

Ports ``packages/experimental/liveshare/src/viewer-channel.ts``.

The viewer page speaks this channel instead of the owner's HTTP API, so the Relay
stays ignorant of DSH endpoints and payloads: it forwards the encoded value and the
owner's gateway is the only reader. This module owns the request vocabulary and the
fail-closed parser both faces of that channel share, so the Relay can refuse a body
that is not a viewer request before it ever reaches the owner.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict, TypeGuard, cast

# Page global the Relay's carrier installs on a viewer page.
LIVESHARE_VIEWER_GLOBAL = "__MAGI_LIVESHARE_VIEWER__"

# Refusal code for an endpoint a share reader may not call.
VIEWER_READ_ONLY_CODE = "liveshare/read-only"

_MAX_SAFE_INTEGER = 2**53 - 1


class ViewerCallRequest(TypedDict):
    """One unary Host RPC the viewer asks the owner to perform."""

    op: Literal["call"]
    # Absolute Connection channel path the client posted to, such as `/api/session/page`.
    path: str
    # Client request envelope the owner's gateway dispatch reads.
    body: Any


class ViewerStreamOpenRequest(TypedDict):
    """Open one Host stream the viewer consumes through repeated polls."""

    op: Literal["stream-open"]
    # Viewer-minted stream identity, unique within one share.
    id: int
    # Canonical Remote endpoint or gateway-owned stream name.
    endpoint: str
    # Decoded carrier payload for that stream.
    payload: Any


class ViewerStreamNextRequest(TypedDict):
    """One poll for the next value of an open stream."""

    op: Literal["stream-next"]
    id: int


class ViewerStreamCancelRequest(TypedDict):
    """Release one open stream when its consumer stops."""

    op: Literal["stream-cancel"]
    id: int


class ViewerAssetRequest(TypedDict):
    """Read one resource of the owner's served page."""

    op: Literal["asset"]
    # Page-relative path and query without a leading slash.
    path: str


class ViewerStreamFailure(TypedDict):
    """A stream's terminal failure, as the owner reported it."""

    code: str
    message: str
    details: dict[str, Any]


class ViewerStreamValue(TypedDict, total=False):
    """One value of an open stream, or its end."""

    # Values one answer carries, in stream order.
    values: list[Any]
    # A single value, when the host answers one at a time.
    value: Any
    # The stream ended.
    end: bool
    # The owner honoured a wait and the viewer should poll again.
    pending: bool
    # The stream failed terminally.
    failure: ViewerStreamFailure


# Every request the viewer sends through the Relay to its owner.
ViewerRequest = (
    ViewerCallRequest
    | ViewerStreamOpenRequest
    | ViewerStreamNextRequest
    | ViewerStreamCancelRequest
    | ViewerAssetRequest
)


def viewer_read_only_answer(endpoint: str) -> dict[str, Any]:
    """Build the owner's refusal answer for one request the reader refuses itself."""
    return {
        "status": 403,
        "body": {
            "ok": False,
            "error": {
                "code": VIEWER_READ_ONLY_CODE,
                "message": f"liveshare: {endpoint} is not readable through a share",
                "details": {},
            },
        },
    }


def _is_record(value: Any) -> TypeGuard[dict[str, Any]]:
    return isinstance(value, dict)


def _stream_id(value: Any) -> int | None:
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 0 < value <= _MAX_SAFE_INTEGER
    ):
        return value
    return None


def parse_viewer_request(value: Any) -> ViewerRequest | None:
    """Validate one decoded viewer request, or None when the body is not one."""
    if not _is_record(value):
        return None
    op = value.get("op")
    if op == "call":
        path = value.get("path")
        if isinstance(path, str) and path.startswith("/") and "body" in value:
            return {"op": "call", "path": path, "body": value["body"]}
        return None
    if op == "stream-open":
        stream_id = _stream_id(value.get("id"))
        endpoint = value.get("endpoint")
        if (
            stream_id is not None
            and isinstance(endpoint, str)
            and endpoint
            and "payload" in value
        ):
            return {
                "op": "stream-open",
                "id": stream_id,
                "endpoint": endpoint,
                "payload": value["payload"],
            }
        return None
    if op == "stream-next":
        stream_id = _stream_id(value.get("id"))
        return {"op": "stream-next", "id": stream_id} if stream_id is not None else None
    if op == "stream-cancel":
        stream_id = _stream_id(value.get("id"))
        return (
            {"op": "stream-cancel", "id": stream_id} if stream_id is not None else None
        )
    if op == "asset":
        path = value.get("path")
        return {"op": "asset", "path": path} if isinstance(path, str) else None
    return None


def normalize_stream_value(value: Any) -> ViewerStreamValue:
    """Project one decoded stream answer into a render-ready value.

    Fail-closed: a value the page cannot read becomes an empty answer that ends
    nothing and grants nothing. ``values`` (a list) wins over a single ``value``;
    ``end``/``pending`` are booleans; a ``failure`` is kept only when it carries a
    non-empty string code.
    """
    if not _is_record(value):
        return {}
    result: ViewerStreamValue = {}
    raw_values = value.get("values")
    if isinstance(raw_values, list):
        result["values"] = list(raw_values)
    elif "value" in value:
        result["value"] = value["value"]
    if value.get("end") is True:
        result["end"] = True
    if value.get("pending") is True:
        result["pending"] = True
    failure = value.get("failure")
    if _is_record(failure) and isinstance(failure.get("code"), str) and failure["code"]:
        result["failure"] = {
            "code": failure["code"],
            "message": failure["message"]
            if isinstance(failure.get("message"), str)
            else "",
            "details": failure["details"] if _is_record(failure.get("details")) else {},
        }
    return result


def viewer_request_target(envelope: Any) -> dict[str, Any] | None:
    """Read the request object one envelope addresses.

    The client writes the same request in two shapes — a unary envelope carrying
    ``payload``, or a stream payload whose ``args.request`` holds it — and both faces
    of the channel have to find the Session it names.
    """
    if not _is_record(envelope):
        return None
    payload = envelope["payload"] if _is_record(envelope.get("payload")) else envelope
    args = payload.get("args")
    if _is_record(args) and _is_record(args.get("request")):
        return cast(dict[str, Any], args["request"])
    return cast(dict[str, Any], payload)


__all__ = [
    "LIVESHARE_VIEWER_GLOBAL",
    "VIEWER_READ_ONLY_CODE",
    "ViewerAssetRequest",
    "ViewerCallRequest",
    "ViewerRequest",
    "ViewerStreamCancelRequest",
    "ViewerStreamNextRequest",
    "ViewerStreamOpenRequest",
    "ViewerStreamValue",
    "normalize_stream_value",
    "parse_viewer_request",
    "viewer_read_only_answer",
    "viewer_request_target",
]
