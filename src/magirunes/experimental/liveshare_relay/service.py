"""The mounted relay service and the small HTTP runner that owns the whole stack.

The service's ASGI app is the same object a host mounts or a probe drives. The
runner is deliberately minimal: it serves the relay's own JSON endpoints over
HTTP/1.1 with content-length bodies, so a deployment can start the relay without
depending on a web framework.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from animas import Context, Service
from magimoire.credentials.engine import CredentialRef
from magimoire.profiles.launcher import default_home_dir

from magirunes.experimental.liveshare_owner.gateway import SessionOwnerGateway
from magirunes.experimental.liveshare_protocol.identity import IdentityTriple
from magirunes.experimental.liveshare_relay.app import (
    LiveshareRelayApp,
    OwnerGateway,
    RejectingOwnerGateway,
)
from magirunes.experimental.liveshare_relay.auth import (
    Authenticator,
    DenyAuthenticator,
    TokenAuthenticator,
)
from magirunes.experimental.liveshare_relay.storage import (
    InMemoryRelayStorage,
    JsonFileRelayStorage,
    RelayStorage,
)

# Canonical identity the relay's default owner authenticator returns for the
# operator whose token is configured through credentials or env. The token is a
# shared secret; this identity is recorded as the owner_key of shares the
# default-authenticated operator creates.
_DEFAULT_OWNER_IDENTITY = IdentityTriple("liveshare", "owner", "owner")


def identity_of(value: Any) -> IdentityTriple | None:
    """Read one configured identity, accepting the dataclass or a plain record."""
    if isinstance(value, IdentityTriple):
        return value
    if isinstance(value, dict) and all(
        isinstance(value.get(key), str) and value[key]
        for key in ("provider_id", "tenant_id", "subject_id")
    ):
        return IdentityTriple(
            value["provider_id"], value["tenant_id"], value["subject_id"]
        )
    return None


def authenticator_of(value: Any) -> Authenticator:
    """Build one authenticator from a configured token-to-identity map."""
    if isinstance(value, Authenticator):
        return value
    tokens: dict[str, IdentityTriple] = {}
    if isinstance(value, dict):
        for token, raw in value.items():
            identity = identity_of(raw)
            if isinstance(token, str) and identity is not None:
                tokens[token] = identity
    return TokenAuthenticator(tokens) if tokens else DenyAuthenticator()


def storage_of(value: Any) -> RelayStorage:
    """Build the configured storage backend.

    Returns the value as-is when it is already a ``RelayStorage``, builds a
    durable ``JsonFileRelayStorage`` for ``{"type": "json", "path": ...}``
    config, and otherwise falls back to in-memory storage. The relay service
    supplies the profile-home JSON path by default before calling this.
    """
    if isinstance(value, RelayStorage):
        return value
    if isinstance(value, dict) and value.get("type") == "json":
        path = value.get("path")
        if isinstance(path, str) and path:
            return JsonFileRelayStorage(path)
    return InMemoryRelayStorage()


def _resolve_owner_token(ctx: Context, cfg: dict[str, Any]) -> str | None:
    """Resolve the owner token from config, credentials, or env (else None)."""
    explicit = cfg.get("ownerToken")
    if isinstance(explicit, str) and explicit:
        return explicit
    creds = ctx.get("credentials", None, strict=False)
    if creds is not None:
        resolved = creds.resolve(CredentialRef("MAGI_LIVESHARE_OWNER_TOKEN"))
        if resolved is not None and resolved.get("value"):
            return str(resolved["value"])
    value = os.environ.get("MAGI_LIVESHARE_OWNER_TOKEN")
    return value or None


class LiveshareRelayService(Service):
    """``ctx.liveshareRelay``: an owned relay with pluggable auth and storage."""

    def __init__(self, ctx: Context, config: dict[str, Any] | None = None) -> None:
        super().__init__(ctx, "liveshareRelay")
        cfg = dict(config or {})
        gateway = cfg.get("gateway")
        if isinstance(gateway, OwnerGateway):
            self.gateway: OwnerGateway = gateway
        elif ctx.get("sessions", None, strict=False) is not None:
            self.gateway = SessionOwnerGateway(ctx)
        else:
            self.gateway = RejectingOwnerGateway()
        storage_cfg = cfg.get("storage")
        if storage_cfg is None:
            env_state = cfg.get("storagePath") or os.environ.get(
                "MAGI_LIVESHARE_RELAY_STATE"
            )
            if isinstance(env_state, str) and env_state:
                storage_cfg = {"type": "json", "path": env_state}
            else:
                # Durable by default: file-backed storage under the profile home,
                # so shares survive a relay restart without any env configuration.
                storage_cfg = {
                    "type": "json",
                    "path": str(default_home_dir() / "liveshare-relay-state.json"),
                }
        relay_url = str(
            cfg.get("relayUrl")
            or os.environ.get("MAGI_LIVESHARE_RELAY_URL")
            or "http://127.0.0.1"
        )
        # Token authenticator wired from credentials/env by default. An explicit
        # ownerTokens config wins; otherwise the operator's token from
        # MAGI_LIVESHARE_OWNER_TOKEN (resolved through credentials or env) is
        # accepted. With no token configured at all, fail-closed with DenyAuthenticator.
        if "ownerTokens" in cfg:
            owner_auth = authenticator_of(cfg["ownerTokens"])
        else:
            token = _resolve_owner_token(ctx, cfg)
            owner_auth = (
                TokenAuthenticator({token: _DEFAULT_OWNER_IDENTITY})
                if token
                else DenyAuthenticator()
            )
        self.app = LiveshareRelayApp(
            storage=storage_of(storage_cfg),
            owner_auth=owner_auth,
            viewer_auth=authenticator_of(cfg.get("viewerTokens")),
            gateway=self.gateway,
            relay_url=relay_url,
        )

    async def serve(
        self, host: str = "127.0.0.1", port: int = 0
    ) -> tuple[asyncio.AbstractServer, int]:
        """Start the relay HTTP server and return it with its bound port."""

        async def handle(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            await handle_connection(self.app, reader, writer)

        server = await asyncio.start_server(handle, host, port)
        bound = server.sockets[0].getsockname()[1]
        return server, bound


async def respond_error(send: Any) -> None:
    """Answer a malformed request line without involving the relay app."""
    await send(
        {
            "type": "http.response.start",
            "status": 400,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send(
        {
            "type": "http.response.body",
            "body": json.dumps({"error": "malformed-request"}).encode("utf-8"),
        }
    )


async def handle_connection(app: LiveshareRelayApp, reader: Any, writer: Any) -> None:
    """Serve one HTTP/1.1 connection with content-length request bodies."""
    delivered = False

    async def receive() -> dict[str, Any]:
        nonlocal delivered
        if delivered:
            return {"type": "http.disconnect"}
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            lines = [
                f"HTTP/1.1 {message['status']} OK",
                "Connection: close",
            ]
            for key, value in message.get("headers", []):
                lines.append(f"{key.decode('latin-1')}: {value.decode('latin-1')}")
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        else:
            writer.write(message.get("body", b""))

    try:
        line = await reader.readline()
        if not line:
            return
        parts = line.decode("latin-1").split()
        if len(parts) != 3:
            await respond_error(send)
        else:
            method, target, _version = parts
            headers: dict[str, str] = {}
            while True:
                header_line = await reader.readline()
                if header_line in (b"\r\n", b"\n", b""):
                    break
                key, separator, value = header_line.decode("latin-1").partition(":")
                if separator:
                    headers[key.strip().lower()] = value.strip()
            length_text = headers.get("content-length", "0")
            try:
                length = int(length_text)
            except ValueError:
                length = 0
            body = await reader.readexactly(length) if length > 0 else b""
            path, _, query = target.partition("?")
            await app(
                {
                    "type": "http",
                    "method": method,
                    "path": path,
                    "query_string": query.encode("latin-1"),
                    "headers": [
                        (key.encode("latin-1"), value.encode("latin-1"))
                        for key, value in headers.items()
                    ],
                },
                receive,
                send,
            )
        await writer.drain()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        writer.close()


async def apply(ctx: Context, config: dict[str, Any] | None = None) -> None:
    """Mount the owned relay on ``ctx.liveshareRelay``."""
    LiveshareRelayService(ctx, config)


apply.inject = []  # type: ignore[attr-defined]

__all__ = [
    "LiveshareRelayService",
    "apply",
    "authenticator_of",
    "handle_connection",
    "identity_of",
    "storage_of",
]
