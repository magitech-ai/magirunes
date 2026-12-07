"""The relay's HTTP surface: owner management, gateway reads, and viewer routing.

The ASGI app has no framework dependency, so the same object can be mounted by a
host, driven by httpx.ASGITransport in probes, or served by the small runner in
``service.py``. Every identity used for an authorization decision comes from an
authenticator, never from a request body.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol, cast, runtime_checkable
from urllib.parse import parse_qs

from magirunes.experimental.liveshare_protocol import (
    identity_key_of,
    parse_viewer_request,
)
from magirunes.experimental.liveshare_protocol.identity import IdentityTriple
from magirunes.experimental.liveshare_relay.auth import (
    Authenticator,
    DenyAuthenticator,
    gateway_token_matches,
)
from magirunes.experimental.liveshare_relay.storage import (
    InMemoryRelayStorage,
    RelayStorage,
)
from magirunes.experimental.liveshare_relay.types import (
    RelayError,
    ShareRecord,
    access_state_of,
    gateway_token_hash,
    new_gateway_token,
    now_iso,
    public_share_of,
    validate_share_fields,
    viewer_admitted,
    viewer_context_of,
)

Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]


@runtime_checkable
class OwnerGateway(Protocol):
    """Where a viewer request is routed once the relay has admitted it."""

    async def dispatch(
        self,
        share_id: str,
        viewer: IdentityTriple,
        body: dict[str, Any],
    ) -> tuple[int, Any]: ...


class RejectingOwnerGateway:
    """Default gateway: no owner is connected, so no request is routed."""

    async def dispatch(
        self,
        share_id: str,
        viewer: IdentityTriple,
        body: dict[str, Any],
    ) -> tuple[int, Any]:
        return 503, {"error": "owner-offline"}


async def read_body(receive: Receive) -> bytes:
    """Read one complete ASGI request body."""
    chunks: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def parse_body(raw: bytes) -> dict[str, Any]:
    """Read one JSON object body, or refuse it."""
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise RelayError("invalid-json", "request body is not JSON", 400) from None
    if not isinstance(value, dict):
        raise RelayError("invalid-json", "request body must be an object", 400)
    return value


async def respond(send: Send, status: int, payload: Any) -> None:
    """Send one JSON response (or an empty body for 204)."""
    headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"cache-control", b"no-store"),
    ]
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": headers,
        }
    )
    body = b"" if status == 204 else json.dumps(payload).encode("utf-8")
    await send({"type": "http.response.body", "body": body})


class LiveshareRelayApp:
    """The relay's authorization, admission and routing rules."""

    def __init__(
        self,
        storage: RelayStorage | None = None,
        owner_auth: Authenticator | None = None,
        viewer_auth: Authenticator | None = None,
        gateway: OwnerGateway | None = None,
        *,
        relay_url: str = "https://relay.example",
    ) -> None:
        self.storage = storage or InMemoryRelayStorage()
        self.owner_auth = owner_auth or DenyAuthenticator()
        self.viewer_auth = viewer_auth or DenyAuthenticator()
        self.gateway = gateway or RejectingOwnerGateway()
        self.relay_url = relay_url.rstrip("/")

    async def _owner_for(self, headers: Mapping[str, str]) -> IdentityTriple:
        identity = await self.owner_auth.authenticate(headers)
        if identity is None:
            raise RelayError(
                "owner-unauthorized", "owner credential is missing or invalid", 401
            )
        return identity

    async def _viewer_for(self, headers: Mapping[str, str]) -> IdentityTriple:
        identity = await self.viewer_auth.authenticate(headers)
        if identity is None:
            raise RelayError(
                "viewer-unauthorized", "viewer credential is missing or invalid", 401
            )
        return identity

    async def _owned_share(
        self, share_id: str, headers: Mapping[str, str]
    ) -> ShareRecord:
        owner = await self._owner_for(headers)
        share = await self.storage.get(share_id)
        if share is None:
            raise RelayError("share-not-found", "share is not registered", 404)
        if share["owner_key"] != identity_key_of(owner):
            raise RelayError("owner-forbidden", "share belongs to another owner", 403)
        return share

    async def _admitted_share(
        self, share_id: str, headers: Mapping[str, str]
    ) -> tuple[ShareRecord, IdentityTriple]:
        viewer = await self._viewer_for(headers)
        share = await self.storage.get(share_id)
        if share is None:
            raise RelayError("share-not-found", "share is not registered", 404)
        if not viewer_admitted(share, viewer):
            raise RelayError(
                "viewer-forbidden", "viewer is not admitted to this share", 403
            )
        return share, viewer

    async def dispatch(  # noqa: PLR0912 -- one explicit branch per wire route
        self,
        method: str,
        path: str,
        headers: Mapping[str, str],
        query: Mapping[str, list[str]],
        raw: bytes,
    ) -> tuple[int, Any]:
        """Route one request, returning its status and JSON payload."""
        if method == "GET" and path == "/__liveshare/health":
            return 200, {"status": "ok"}

        if method == "POST" and path == "/__liveshare/shares":
            owner = await self._owner_for(headers)
            fields = validate_share_fields(parse_body(raw), creating=True)
            share_id = secrets.token_urlsafe(12)
            token = new_gateway_token()
            created = cast(
                ShareRecord,
                {
                    "share_id": share_id,
                    "owner_key": identity_key_of(owner),
                    "gateway_token_hash": gateway_token_hash(token),
                    "revision": 1,
                    "created_at": now_iso(),
                    "relay": self.relay_url,
                    **fields,
                },
            )
            await self.storage.put(created)
            return 201, {
                "shareId": share_id,
                "gatewayToken": token,
                "link": f"{self.relay_url}/s/{share_id}",
            }

        if method == "GET" and path == "/__liveshare/shares":
            owner = await self._owner_for(headers)
            key = identity_key_of(owner)
            shares = [
                public_share_of(item)
                for item in await self.storage.all()
                if item["owner_key"] == key
            ]
            return 200, {"shares": shares}

        if method == "GET" and path == "/__liveshare/requests":
            share_ids = query.get("shareId", [])
            if not share_ids or not share_ids[0]:
                raise RelayError("invalid-request", "shareId is required", 400)
            share = await self.storage.get(share_ids[0])
            if share is None:
                raise RelayError("share-not-found", "share is not registered", 404)
            if not gateway_token_matches(share, headers):
                raise RelayError(
                    "gateway-unauthorized", "gateway token is invalid", 401
                )
            return 200, access_state_of(share)

        prefix = "/__liveshare/shares/"
        if path.startswith(prefix):
            tail = path[len(prefix) :].split("/")
            if len(tail) > 2 or not tail[0]:
                raise RelayError("invalid-request", "unknown share route", 404)
            share_id = tail[0]
            action = tail[1] if len(tail) == 2 else ""
            if action == "rpc" and method == "POST":
                share, viewer = await self._admitted_share(share_id, headers)
                body = parse_body(raw)
                # A forwarded body must be a viewer-channel request; the Relay is
                # the only reader that can reject one before the owner sees it.
                if parse_viewer_request(body) is None:
                    raise RelayError(
                        "invalid-request", "body is not a viewer request", 400
                    )
                status, payload = await self.gateway.dispatch(share_id, viewer, body)
                return 200, {
                    "status": status,
                    "body": payload,
                    "revision": share["revision"],
                }
            if action == "" and method == "GET":
                share, _viewer = await self._admitted_share(share_id, headers)
                return 200, public_share_of(share)
            if action == "context" and method == "GET":
                share, _viewer = await self._admitted_share(share_id, headers)
                return 200, viewer_context_of(share)
            if action == "" and method == "PATCH":
                share = await self._owned_share(share_id, headers)
                changed = validate_share_fields(parse_body(raw), creating=False)
                updated = cast(
                    ShareRecord,
                    {
                        **share,
                        **changed,
                        "revision": share["revision"] + 1,
                    },
                )
                await self.storage.put(updated)
                return 200, public_share_of(updated)
            if action == "" and method == "DELETE":
                await self._owned_share(share_id, headers)
                await self.storage.delete(share_id)
                return 204, None
        raise RelayError("not-found", "no such relay route", 404)

    async def __call__(
        self, scope: dict[str, Any], receive: Receive, send: Send
    ) -> None:
        """Serve one ASGI HTTP request."""
        if scope["type"] != "http":
            return
        method = scope["method"]
        path = scope["path"]
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        raw = await read_body(receive)
        try:
            status, payload = await self.dispatch(method, path, headers, query, raw)
        except RelayError as error:
            status, payload = (
                error.status,
                {"error": error.code, "message": error.message},
            )
        except Exception:
            status, payload = (
                500,
                {
                    "error": "relay-error",
                    "message": "relay could not serve the request",
                },
            )
        await respond(send, status, payload)


__all__ = [
    "LiveshareRelayApp",
    "OwnerGateway",
    "RejectingOwnerGateway",
    "parse_body",
    "read_body",
    "respond",
]
