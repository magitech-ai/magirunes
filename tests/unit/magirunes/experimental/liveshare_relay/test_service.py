"""Relay service mounting, configuration and the owned HTTP runner."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from animas import Context

from magirunes.experimental.liveshare_protocol import IdentityTriple
from magirunes.experimental.liveshare_relay import component
from magirunes.experimental.liveshare_relay.app import RejectingOwnerGateway
from magirunes.experimental.liveshare_relay.auth import (
    DenyAuthenticator,
    TokenAuthenticator,
)
from magirunes.experimental.liveshare_relay.service import (
    LiveshareRelayService,
    authenticator_of,
    handle_connection,
    identity_of,
    storage_of,
)
from magirunes.experimental.liveshare_relay.storage import (
    InMemoryRelayStorage,
    JsonFileRelayStorage,
)

OWNER = {"provider_id": "prov", "tenant_id": "tenant", "subject_id": "owner"}
VIEWER = IdentityTriple("prov", "tenant", "viewer")


class FakeReader:
    def __init__(
        self,
        lines: list[bytes],
        body: bytes = b"",
        readline_error: Exception | None = None,
        readbody_error: Exception | None = None,
    ) -> None:
        self.lines = list(lines)
        self.body = body
        self.readline_error = readline_error
        self.readbody_error = readbody_error

    async def readline(self) -> bytes:
        if self.readline_error is not None:
            raise self.readline_error
        return self.lines.pop(0) if self.lines else b""

    async def readexactly(self, _length: int) -> bytes:
        if self.readbody_error is not None:
            raise self.readbody_error
        return self.body


class FakeWriter:
    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        self.written.append(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


def test_identity_of() -> None:
    assert identity_of(VIEWER) is VIEWER
    assert identity_of(OWNER) == IdentityTriple("prov", "tenant", "owner")
    assert (
        identity_of({"provider_id": "prov", "tenant_id": "", "subject_id": "s"}) is None
    )
    assert (
        identity_of({"provider_id": "prov", "tenant_id": "t", "subject_id": 3}) is None
    )
    assert identity_of("not an identity") is None


def test_authenticator_of() -> None:
    deny = DenyAuthenticator()
    assert authenticator_of(deny) is deny
    built = authenticator_of({"token": OWNER, "bad": {"provider_id": "p"}})
    assert isinstance(built, TokenAuthenticator)
    assert isinstance(authenticator_of({"bad": "value"}), DenyAuthenticator)
    assert isinstance(authenticator_of(None), DenyAuthenticator)


def test_storage_of(tmp_path: Path) -> None:
    memory = InMemoryRelayStorage()
    assert storage_of(memory) is memory
    assert isinstance(
        storage_of({"type": "json", "path": str(tmp_path / "s.json")}),
        JsonFileRelayStorage,
    )
    assert isinstance(storage_of({"type": "json", "path": ""}), InMemoryRelayStorage)
    assert isinstance(storage_of({"type": "json"}), InMemoryRelayStorage)
    assert isinstance(storage_of({"type": "memory"}), InMemoryRelayStorage)
    assert isinstance(storage_of(None), InMemoryRelayStorage)


def test_service_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    service = LiveshareRelayService(Context())
    assert isinstance(service.gateway, RejectingOwnerGateway)
    # Durable by default: file-backed storage under the profile home.
    assert isinstance(service.app.storage, JsonFileRelayStorage)
    assert service.app.storage.path == tmp_path / "liveshare-relay-state.json"
    gateway = RejectingOwnerGateway()
    service = LiveshareRelayService(
        Context(),
        {
            "gateway": gateway,
            "ownerTokens": {"owner-token": OWNER},
            "viewerTokens": {"viewer-token": OWNER},
            "storage": {"type": "json", "path": "/tmp/opencode/relay-share-test.json"},
            "relayUrl": "https://relay.test/",
        },
    )
    assert service.gateway is gateway
    assert isinstance(service.app.storage, JsonFileRelayStorage)
    assert service.app.relay_url == "https://relay.test"


async def test_component_mount() -> None:
    ctx = Context()
    await component.apply(ctx, {"ownerTokens": {"owner-token": OWNER}})
    service = ctx.get("liveshareRelay")
    assert isinstance(service, LiveshareRelayService)
    assert isinstance(service.app.owner_auth, TokenAuthenticator)


async def test_owned_http_server() -> None:
    service = LiveshareRelayService(Context(), {"ownerTokens": {"owner-token": OWNER}})
    server, port = await service.serve("127.0.0.1", 0)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as http:
            response = await http.get("/__liveshare/health")
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}
    finally:
        server.close()
        await server.wait_closed()


async def test_handle_connection_normal_request() -> None:
    app = LiveshareRelayService(Context()).app
    reader = FakeReader(
        [
            b"GET /__liveshare/health HTTP/1.1\r\n",
            b"Host: relay\r\n",
            b"no-colon-header\r\n",
            b"\r\n",
        ]
    )
    writer = FakeWriter()
    await handle_connection(app, reader, writer)
    joined = b"".join(writer.written)
    assert b"HTTP/1.1 200 OK" in joined
    assert json.dumps({"status": "ok"}).encode() in joined
    assert writer.closed is True


async def test_handle_connection_malformed_request_line() -> None:
    app = LiveshareRelayService(Context()).app
    writer = FakeWriter()
    await handle_connection(app, FakeReader([b"GARBAGE\r\n"]), writer)
    joined = b"".join(writer.written)
    assert b"HTTP/1.1 400 OK" in joined
    assert b"malformed-request" in joined


async def test_handle_connection_invalid_length() -> None:
    app = LiveshareRelayService(Context()).app
    reader = FakeReader(
        [
            b"GET /__liveshare/health HTTP/1.1\r\n",
            b"Content-Length: not-a-number\r\n",
            b"\r\n",
        ]
    )
    writer = FakeWriter()
    await handle_connection(app, reader, writer)
    assert b"HTTP/1.1 200 OK" in b"".join(writer.written)


async def test_handle_connection_empty_first_line() -> None:
    writer = FakeWriter()
    await handle_connection(
        LiveshareRelayService(Context()).app, FakeReader([]), writer
    )
    assert writer.written == []
    assert writer.closed is True


async def test_handle_connection_disconnect() -> None:
    writer = FakeWriter()
    await handle_connection(
        LiveshareRelayService(Context()).app,
        FakeReader([], readline_error=ConnectionError("gone")),
        writer,
    )
    assert writer.closed is True


async def test_handle_connection_truncated_body() -> None:
    writer = FakeWriter()
    reader = FakeReader(
        [b"POST /__liveshare/shares HTTP/1.1\r\n", b"Content-Length: 5\r\n", b"\r\n"],
        readbody_error=asyncio.IncompleteReadError(b"", 5),
    )
    await handle_connection(LiveshareRelayService(Context()).app, reader, writer)
    assert writer.written == []
    assert writer.closed is True


async def test_handle_connection_receive_after_body_is_disconnect() -> None:
    seen: list[dict[str, Any]] = []

    async def app(_scope: Any, receive: Any, send: Any) -> None:
        seen.append(await receive())
        seen.append(await receive())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    writer = FakeWriter()
    await handle_connection(
        app,
        FakeReader([b"GET /x HTTP/1.1\r\n", b"\r\n"]),
        writer,  # type: ignore[arg-type]
    )
    assert seen[1] == {"type": "http.disconnect"}
    assert b"HTTP/1.1 200 OK" in b"".join(writer.written)


async def test_handle_connection_body_is_delivered_once() -> None:
    app = LiveshareRelayService(Context(), {"ownerTokens": {"owner-token": OWNER}}).app
    body = json.dumps({"session_title": "T", "session_ids": ["s"]}).encode()
    reader = FakeReader(
        [
            b"POST /__liveshare/shares HTTP/1.1\r\n",
            b"Authorization: Bearer owner-token\r\n",
            f"Content-Length: {len(body)}\r\n".encode(),
            b"\r\n",
        ],
        body=body,
    )
    writer = FakeWriter()
    await handle_connection(app, reader, writer)
    joined = b"".join(writer.written)
    assert b"HTTP/1.1 201 OK" in joined
    assert b"gatewayToken" in joined
