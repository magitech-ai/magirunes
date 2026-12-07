"""End-to-end probes of the relay's ASGI authorization and routing surface."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from magirunes.experimental.liveshare_protocol import IdentityTriple, identity_key_of
from magirunes.experimental.liveshare_relay.app import (
    LiveshareRelayApp,
    parse_body,
    read_body,
)
from magirunes.experimental.liveshare_relay.auth import TokenAuthenticator
from magirunes.experimental.liveshare_relay.storage import InMemoryRelayStorage
from magirunes.experimental.liveshare_relay.types import (
    RelayError,
    ShareRecord,
    gateway_token_hash,
)

OWNER = IdentityTriple("prov", "tenant", "owner")
VIEWER = IdentityTriple("prov", "tenant", "sub")
OTHER = IdentityTriple("prov", "tenant", "other")
OWNER_HEADER = {"authorization": "Bearer owner-token"}
OTHER_HEADER = {"authorization": "Bearer other-token"}
VIEWER_HEADER = {"authorization": "Bearer viewer-token"}


def make_share(**overrides: Any) -> ShareRecord:
    base: dict[str, Any] = {
        "share_id": "s1",
        "owner_key": identity_key_of(OWNER),
        "session_ids": ["session-1"],
        "session_title": "Title",
        "relay": "https://relay.example",
        "gateway_token_hash": gateway_token_hash("gateway-token"),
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


def make_app(
    gateway: Any = None, storage: InMemoryRelayStorage | None = None
) -> LiveshareRelayApp:
    return LiveshareRelayApp(
        storage=storage or InMemoryRelayStorage(),
        owner_auth=TokenAuthenticator({"owner-token": OWNER, "other-token": OTHER}),
        viewer_auth=TokenAuthenticator({"viewer-token": VIEWER}),
        gateway=gateway,
        relay_url="https://relay.example/",
    )


def client(app: LiveshareRelayApp) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://relay.example"
    )


def create_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"session_title": "Title", "session_ids": ["session-1"]}
    body.update(overrides)
    return body


class Gateway:
    """Owner gateway stand-in that records the actor the relay asserted."""

    def __init__(self, status: int = 200, body: Any = None) -> None:
        self.status = status
        self.body = body if body is not None else {"echoed": True}
        self.calls: list[tuple[str, IdentityTriple, dict[str, Any]]] = []

    async def dispatch(
        self, share_id: str, viewer: IdentityTriple, body: dict[str, Any]
    ) -> tuple[int, Any]:
        self.calls.append((share_id, viewer, body))
        return self.status, self.body


async def test_health_and_unknown_route() -> None:
    app = make_app()
    async with client(app) as http:
        assert (await http.get("/__liveshare/health")).json() == {"status": "ok"}
        response = await http.get("/nope")
        assert response.status_code == 404
        assert response.json()["error"] == "not-found"


async def test_create_share_defaults_to_view_and_no_fork() -> None:
    app = make_app()
    async with client(app) as http:
        response = await http.post(
            "/__liveshare/shares", json=create_body(), headers=OWNER_HEADER
        )
        assert response.status_code == 201
        body = response.json()
        share = await app.storage.get(body["shareId"])
        assert share is not None
        assert share["session_mode"] == "view"
        assert share["allows_fork"] is False
        assert share["access_mode"] == "open"
        assert share["allowed_subject_ids"] == []
        assert share["expires_at"] is None
        assert share["relay"] == "https://relay.example"
        assert share["owner_key"] == identity_key_of(OWNER)
        assert share["gateway_token_hash"] == gateway_token_hash(body["gatewayToken"])
        assert body["link"] == f"https://relay.example/s/{body['shareId']}"


async def test_create_requires_owner_and_valid_fields() -> None:
    async with client(make_app()) as http:
        response = await http.post("/__liveshare/shares", json=create_body())
        assert response.status_code == 401
        assert response.json()["error"] == "owner-unauthorized"
        response = await http.post(
            "/__liveshare/shares",
            json=create_body(session_title=""),
            headers=OWNER_HEADER,
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid-share"


async def test_create_accepts_explicit_tier_and_acl() -> None:
    app = make_app()
    body = create_body(
        session_mode="write",
        allows_fork=True,
        access_mode="selected",
        allowed_subject_ids=["sub"],
        expires_at="2030-01-01T00:00:00Z",
    )
    async with client(app) as http:
        response = await http.post(
            "/__liveshare/shares", json=body, headers=OWNER_HEADER
        )
        assert response.status_code == 201
        share = await app.storage.get(response.json()["shareId"])
        assert share is not None
        assert share["session_mode"] == "write"
        assert share["allows_fork"] is True
        assert share["allowed_subject_ids"] == ["sub"]
        assert share["expires_at"] == "2030-01-01T00:00:00Z"


async def test_owner_list_only_returns_own_shares() -> None:
    app = make_app()
    await app.storage.put(make_share())
    await app.storage.put(make_share(share_id="s2", owner_key=identity_key_of(OTHER)))
    async with client(app) as http:
        response = await http.get("/__liveshare/shares", headers=OWNER_HEADER)
        assert response.status_code == 200
        assert [item["shareId"] for item in response.json()["shares"]] == ["s1"]


async def test_gateway_requests_reads_access_state() -> None:
    app = make_app()
    await app.storage.put(make_share())
    async with client(app) as http:
        assert (await http.get("/__liveshare/requests")).status_code == 400
        assert (
            await http.get("/__liveshare/requests?shareId=missing")
        ).status_code == 404
        assert (await http.get("/__liveshare/requests?shareId=s1")).status_code == 401
        response = await http.get(
            "/__liveshare/requests?shareId=s1",
            headers={"authorization": "Bearer gateway-token"},
        )
        assert response.status_code == 200
        state = response.json()
        assert state["version"] == 1
        assert state["accessMode"] == "open"
        assert state["sessionMode"] == "view"
        assert state["allowsFork"] is False
        assert "expiresAt" not in state
        assert "gatewayTokenHash" not in state


async def test_viewer_read_is_admission_checked() -> None:
    app = make_app()
    await app.storage.put(make_share())
    async with client(app) as http:
        assert (await http.get("/__liveshare/shares/s1")).status_code == 401
        assert (
            await http.get("/__liveshare/shares/missing", headers=VIEWER_HEADER)
        ).status_code == 404
        selected = make_share(access_mode="selected", allowed_subject_ids=["other"])
        await app.storage.put(selected)
        assert (
            await http.get("/__liveshare/shares/s1", headers=VIEWER_HEADER)
        ).status_code == 403
        await app.storage.put(make_share())
        response = await http.get("/__liveshare/shares/s1", headers=VIEWER_HEADER)
        assert response.status_code == 200
        body = response.json()
        assert body["shareId"] == "s1"
        assert body["sessionMode"] == "view"
        assert "gatewayTokenHash" not in body
        assert "owner_key" not in body


async def test_viewer_rpc_routes_only_admitted_requests() -> None:
    gateway = Gateway(status=202, body={"ok": 1})
    app = make_app(gateway=gateway)
    await app.storage.put(make_share())
    body = {"op": "call", "path": "/api/session/prompt", "body": {"text": "hi"}}
    async with client(app) as http:
        assert (
            await http.post("/__liveshare/shares/s1/rpc", json=body)
        ).status_code == 401
        # A body that is not a viewer-channel request is refused before the owner.
        assert (
            await http.post(
                "/__liveshare/shares/s1/rpc",
                json={"op": "session.prompt", "id": 4},
                headers=VIEWER_HEADER,
            )
        ).status_code == 400
        response = await http.post(
            "/__liveshare/shares/s1/rpc", json=body, headers=VIEWER_HEADER
        )
        assert response.status_code == 200
        assert response.json() == {"status": 202, "body": {"ok": 1}, "revision": 1}
    assert gateway.calls == [("s1", VIEWER, body)]


async def test_rpc_without_connected_owner_is_unavailable() -> None:
    app = make_app()
    await app.storage.put(make_share())
    async with client(app) as http:
        response = await http.post(
            "/__liveshare/shares/s1/rpc",
            json={"op": "call", "path": "/api/session/prompt", "body": {"id": 1}},
            headers=VIEWER_HEADER,
        )
    assert response.json()["body"] == {"error": "owner-offline"}


async def test_viewer_context_route_is_admission_checked() -> None:
    app = make_app()
    await app.storage.put(make_share())
    async with client(app) as http:
        assert (await http.get("/__liveshare/shares/s1/context")).status_code == 401
        response = await http.get(
            "/__liveshare/shares/s1/context", headers=VIEWER_HEADER
        )
        assert response.status_code == 200
        body = response.json()
        assert body["shareId"] == "s1"
        assert body["capabilities"]["sessionMode"] == "view"
        assert body["capabilities"]["fork"] == {"allowed": False}
        assert "gatewayToken" not in body


async def test_owner_updates_share_with_revision() -> None:
    app = make_app()
    await app.storage.put(make_share())
    async with client(app) as http:
        assert (
            await http.patch(
                "/__liveshare/shares/s1",
                json={"session_mode": "write"},
                headers=OTHER_HEADER,
            )
        ).status_code == 403
        assert (
            await http.patch(
                "/__liveshare/shares/missing", json={}, headers=OWNER_HEADER
            )
        ).status_code == 404
        assert (
            await http.patch(
                "/__liveshare/shares/s1",
                json={"session_mode": "owner"},
                headers=OWNER_HEADER,
            )
        ).status_code == 400
        response = await http.patch(
            "/__liveshare/shares/s1",
            json={"session_mode": "write", "allows_fork": True},
            headers=OWNER_HEADER,
        )
        assert response.status_code == 200
        assert response.json()["revision"] == 2
        assert response.json()["sessionMode"] == "write"
        share = await app.storage.get("s1")
        assert share is not None
        assert share["session_mode"] == "write"
        assert share["allows_fork"] is True


async def test_owner_deletes_share() -> None:
    app = make_app()
    await app.storage.put(make_share())
    async with client(app) as http:
        assert (
            await http.delete("/__liveshare/shares/s1", headers=OTHER_HEADER)
        ).status_code == 403
        response = await http.delete("/__liveshare/shares/s1", headers=OWNER_HEADER)
        assert response.status_code == 204
        assert response.content == b""
    assert await app.storage.get("s1") is None


async def test_malformed_share_routes_and_bodies() -> None:
    async with client(make_app()) as http:
        assert (
            await http.get("/__liveshare/shares/", headers=VIEWER_HEADER)
        ).status_code == 404
        assert (
            await http.get("/__liveshare/shares/s1/extra", headers=VIEWER_HEADER)
        ).status_code == 404
        response = await http.post(
            "/__liveshare/shares", content=b"not json", headers=OWNER_HEADER
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid-json"
        response = await http.post(
            "/__liveshare/shares", content=b"[]", headers=OWNER_HEADER
        )
        assert response.status_code == 400


async def test_unexpected_failure_is_500(monkeypatch: Any) -> None:
    app = make_app()

    async def boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(app, "dispatch", boom)
    async with client(app) as http:
        response = await http.get("/__liveshare/health")
    assert response.status_code == 500
    assert response.json()["error"] == "relay-error"


async def test_non_http_scope_is_ignored() -> None:
    app = make_app()

    async def receive() -> dict[str, Any]:
        return {"type": "lifespan.startup"}

    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app({"type": "lifespan"}, receive, send)
    assert sent == []


def test_parse_body() -> None:
    assert parse_body(b"") == {}
    assert parse_body(b'{"a": 1}') == {"a": 1}
    for raw in (b"nope", b"[]", b"\xff"):
        with pytest.raises(RelayError) as raised:
            parse_body(raw)
        assert raised.value.code == "invalid-json"


async def test_read_body() -> None:
    async def disconnect() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    assert await read_body(disconnect) == b""
    chunks = iter(
        [
            {"type": "http.request", "body": b"a", "more_body": True},
            {"type": "http.request", "body": b"b", "more_body": False},
        ]
    )

    async def receive() -> dict[str, Any]:
        return next(chunks)

    assert await read_body(receive) == b"ab"
