"""Owner share operations against the real owned relay."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from magirunes.experimental.liveshare_owner.operations import (
    OwnerOperationError,
    OwnerShareOperations,
)
from magirunes.experimental.liveshare_owner.relay_client import (
    HttpRelayClient,
    RelayClientError,
)
from magirunes.experimental.liveshare_protocol import IdentityTriple
from magirunes.experimental.liveshare_relay.app import LiveshareRelayApp
from magirunes.experimental.liveshare_relay.auth import TokenAuthenticator
from magirunes.experimental.liveshare_relay.types import RelayError

OWNER = IdentityTriple("prov", "tenant", "owner")
RELAY = "https://relay.example"
STATE = "https://relay.example"


def make_operations(tmp_path: Path) -> tuple[OwnerShareOperations, httpx.AsyncClient]:
    app = LiveshareRelayApp(
        owner_auth=TokenAuthenticator({"owner-token": OWNER}),
        viewer_auth=TokenAuthenticator({}),
        relay_url=RELAY,
    )
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=RELAY)
    client = HttpRelayClient(http)
    operations = OwnerShareOperations(
        tmp_path / "owner.json", client, "owner-token", relay_url=RELAY
    )
    return operations, http


async def test_create_and_persist(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        share = await operations.create(
            {"session_title": "T", "session_ids": ["s"], "allows_fork": True}
        )
        assert share["share_id"]
        assert share["session_mode"] == "view"
        assert share["allows_fork"] is True
        assert share["relay"] == RELAY
        assert share["online"] is False
        assert (tmp_path / "owner.json").is_file()
        # A fresh operations object restores the share.
        restored = OwnerShareOperations(
            tmp_path / "owner.json", operations.client, "owner-token"
        )
        assert restored.state.shares[share["share_id"]]["session_title"] == "T"


async def test_create_requires_relay_url(tmp_path: Path) -> None:
    app = LiveshareRelayApp(
        owner_auth=TokenAuthenticator({"owner-token": OWNER}), relay_url=RELAY
    )
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=RELAY)
    async with http:
        operations = OwnerShareOperations(
            tmp_path / "owner.json", HttpRelayClient(http), "owner-token"
        )
        with pytest.raises(OwnerOperationError, match="relay-url-required"):
            await operations.create({"session_title": "T", "session_ids": ["s"]})


async def test_create_validates_body(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        with pytest.raises(RelayError):
            await operations.create({"session_title": "", "session_ids": ["s"]})


async def test_update_share(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        share = await operations.create({"session_title": "T", "session_ids": ["s"]})
        updated = await operations.update(
            share["share_id"], {"session_mode": "write", "allows_fork": True}
        )
        assert updated["session_mode"] == "write"
        assert updated["allows_fork"] is True
        assert updated["revision"] == 2
        with pytest.raises(OwnerOperationError, match="share-not-found"):
            await operations.update("missing", {})
        with pytest.raises(RelayError):
            await operations.update(share["share_id"], {"session_mode": "owner"})


async def test_remove_and_drain(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        share = await operations.create({"session_title": "T", "session_ids": ["s"]})
        assert await operations.remove(share["share_id"]) is True
        with pytest.raises(OwnerOperationError, match="share-not-found"):
            await operations.remove(share["share_id"])


async def test_remove_keeps_pending_on_relay_failure(
    tmp_path: Path, monkeypatch: Any
) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        share = await operations.create({"session_title": "T", "session_ids": ["s"]})

        async def fail(*_args: Any, **_kwargs: Any) -> None:
            raise RelayClientError("relay-error", 500)

        original_delete = operations.client.delete_share
        monkeypatch.setattr(operations.client, "delete_share", fail)
        assert await operations.remove(share["share_id"]) is False
        assert share["share_id"] in operations.state.pending_removals
        monkeypatch.setattr(operations.client, "delete_share", original_delete)
        # drain succeeds once the client works again.
        assert await operations.drain_pending_removals() == 1
        assert share["share_id"] not in operations.state.pending_removals


async def test_missing_relay_fields(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        original = operations.client.create_share
        monkeypatch_client = operations.client

        async def bad_id(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {"gatewayToken": "token"}

        async def bad_token(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {"shareId": "s1"}

        monkeypatch_client.create_share = bad_id  # type: ignore[attr-defined]
        with pytest.raises(OwnerOperationError, match="missing-share-id"):
            await operations.create({"session_title": "T", "session_ids": ["s"]})
        monkeypatch_client.create_share = bad_token  # type: ignore[attr-defined]
        with pytest.raises(OwnerOperationError, match="missing-token"):
            await operations.create({"session_title": "T", "session_ids": ["s"]})
        monkeypatch_client.create_share = original  # type: ignore[attr-defined]


async def test_remove_404_is_idempotent(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        share = await operations.create({"session_title": "T", "session_ids": ["s"]})
        # Delete the relay row directly, then remove through operations: the relay
        # answers 404 and the owed deletion is still cleared.
        await operations.client.delete_share(RELAY, "owner-token", share["share_id"])
        assert await operations.remove(share["share_id"]) is True
        assert share["share_id"] not in operations.state.pending_removals


async def test_drain_skips_unreachable_relay(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        share = await operations.create({"session_title": "T", "session_ids": ["s"]})

        async def fail(*_args: Any, **_kwargs: Any) -> None:
            raise RelayClientError("relay-error", 500)

        original_delete = operations.client.delete_share
        monkeypatch_client = operations.client
        monkeypatch_client.delete_share = fail  # type: ignore[attr-defined]
        assert await operations.remove(share["share_id"]) is False
        assert await operations.drain_pending_removals() == 0
        assert share["share_id"] in operations.state.pending_removals
        monkeypatch_client.delete_share = original_delete  # type: ignore[attr-defined]


async def test_drain_404_delivers(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        share = await operations.create({"session_title": "T", "session_ids": ["s"]})
        original_delete = operations.client.delete_share

        async def fail(*_args: Any, **_kwargs: Any) -> None:
            raise RelayClientError("relay-error", 500)

        async def not_found(*_args: Any, **_kwargs: Any) -> None:
            raise RelayClientError("share-not-found", 404)

        monkeypatch_client = operations.client
        monkeypatch_client.delete_share = fail  # type: ignore[attr-defined]
        assert await operations.remove(share["share_id"]) is False
        assert await operations.drain_pending_removals() == 0
        monkeypatch_client.delete_share = not_found  # type: ignore[attr-defined]
        assert await operations.drain_pending_removals() == 1
        assert share["share_id"] not in operations.state.pending_removals
        monkeypatch_client.delete_share = original_delete  # type: ignore[attr-defined]


async def test_read_access(tmp_path: Path) -> None:
    operations, http = make_operations(tmp_path)
    async with http:
        share = await operations.create({"session_title": "T", "session_ids": ["s"]})
        state = await operations.read_access(share["share_id"])
        assert state["version"] == 1
        with pytest.raises(OwnerOperationError, match="share-not-found"):
            await operations.read_access("missing")
