"""Regression tests for Liveshare durable/secure defaults (magitech-ai/magirunes#144).

With no env/sessions configured the defaults used to be placeholders: empty owner
token, ``relay_url=None``, ``RejectingOwnerGateway``, ``InMemoryRelayStorage``,
``DenyAuthenticator`` and a purely in-memory ``ForkRegistry``. These tests pin the
fail-loud and durable-by-default behavior.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from animas import Context
from magimoire.credentials.engine import CredentialRef, CredentialService

from magirunes.experimental.liveshare.fork_registry import ForkRegistry
from magirunes.experimental.liveshare_owner.component import LiveshareOwnerService
from magirunes.experimental.liveshare_owner.relay_client import HttpRelayClient
from magirunes.experimental.liveshare_relay.auth import (
    DenyAuthenticator,
    TokenAuthenticator,
)
from magirunes.experimental.liveshare_relay.component import LiveshareRelayService
from magirunes.experimental.liveshare_relay.storage import JsonFileRelayStorage


def _env_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Boot with only profile-home defaults plus the operator token and relay URL."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_LIVESHARE_OWNER_TOKEN", "owner-tok-1")
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "http://127.0.0.1:9")


@pytest.mark.asyncio
async def test_owner_relay_round_trip_with_profile_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner and relay boot from profile-home defaults and complete a round trip."""
    _env_defaults(monkeypatch, tmp_path)

    # Relay: durable file-backed storage under the profile home, token
    # authenticator wired from the owner token in env.
    relay_ctx = Context()
    relay = LiveshareRelayService(relay_ctx)
    assert isinstance(relay.app.storage, JsonFileRelayStorage)
    assert relay.app.storage.path == tmp_path / "liveshare-relay-state.json"
    assert isinstance(relay.app.owner_auth, TokenAuthenticator)
    assert not isinstance(relay.app.owner_auth, DenyAuthenticator)

    # Owner: state under the profile home, token + relay URL from env.
    owner_ctx = Context()
    owner = LiveshareOwnerService(owner_ctx)
    assert owner.operations.path == tmp_path / "liveshare-owner-state.json"
    assert owner.operations.owner_token == "owner-tok-1"
    assert owner.operations.relay == "http://127.0.0.1:9"

    # Round trip: owner creates a share on the relay (real HTTP via ASGI, no
    # network), then reads its access state back through the gateway token.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=relay.app), base_url="http://127.0.0.1:9"
    ) as http_client:
        owner = LiveshareOwnerService(
            owner_ctx, {"relayClient": HttpRelayClient(http_client)}
        )
        share = await owner.operations.create(
            {
                "session_title": "Round Trip Share",
                "session_ids": ["session-1"],
            }
        )
        assert share["share_id"]
        assert share["gateway_token"]
        assert share["relay"] == "http://127.0.0.1:9"

        state = await owner.operations.read_access(share["share_id"])
        assert state["version"] == 1
        assert state["accessMode"] == "open"
        assert state["sessionMode"] == "view"

    # The share survived on disk (durable storage under the profile home).
    assert (tmp_path / "liveshare-relay-state.json").is_file()


@pytest.mark.asyncio
async def test_relay_restart_persists_shares(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shares survive a relay restart because storage is file-backed."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_LIVESHARE_OWNER_TOKEN", "owner-tok-1")
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "http://127.0.0.1:9")

    first = LiveshareRelayService(Context())
    assert isinstance(first.app.storage, JsonFileRelayStorage)
    await first.app.storage.put(
        {
            "share_id": "s1",
            "owner_key": "prov:tenant:owner",
            "session_ids": ["session-1"],
            "session_title": "Before Restart",
            "relay": "http://127.0.0.1:9",
            "gateway_token_hash": "hash",
            "access_mode": "open",
            "allowed_subject_ids": [],
            "session_mode": "view",
            "allows_fork": False,
            "expires_at": None,
            "revision": 1,
            "created_at": "2026-01-01T00:00:00Z",
        }
    )

    # A new relay service instance reloads the same document.
    second = LiveshareRelayService(Context())
    share = await second.app.storage.get("s1")
    assert share is not None
    assert share["session_title"] == "Before Restart"
    assert share["owner_key"] == "prov:tenant:owner"


def test_relay_default_owner_authenticator_from_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The relay's default owner authenticator accepts the credential-resolved token."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    ctx = Context()
    creds = CredentialService(ctx)
    creds.set(CredentialRef("MAGI_LIVESHARE_OWNER_TOKEN"), "cred-token-7")

    relay = LiveshareRelayService(ctx)
    authenticator = relay.app.owner_auth
    assert isinstance(authenticator, TokenAuthenticator)
    assert not isinstance(authenticator, DenyAuthenticator)

    identity = asyncio.run(
        authenticator.authenticate({"authorization": "Bearer cred-token-7"})
    )
    assert identity is not None
    # A wrong token is refused.
    assert (
        asyncio.run(authenticator.authenticate({"authorization": "Bearer wrong-token"}))
        is None
    )


def test_fork_registry_default_is_ephemeral(tmp_path: Path) -> None:
    """ForkRegistry is in-memory by default and does not touch the profile home."""
    registry = ForkRegistry()
    assert registry.records == {}
    assert registry.operations == {}
    assert not (tmp_path / "liveshare-forks.json").exists()


def test_relay_default_owner_authenticator_deny_without_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No owner token configured -> fail-closed DenyAuthenticator by default."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    # No MAGI_LIVESHARE_OWNER_TOKEN and no ownerTokens config.
    relay = LiveshareRelayService(Context())
    assert isinstance(relay.app.owner_auth, DenyAuthenticator)


def test_owner_token_falls_through_creds_to_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Credentials resolving to nothing falls through to the env token."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("MAGI_LIVESHARE_OWNER_TOKEN", "env-token")
    ctx = Context()
    CredentialService(ctx)  # no token set -> resolve returns None
    owner = LiveshareOwnerService(ctx, {"relayUrl": "http://127.0.0.1:9"})
    assert owner.operations.owner_token == "env-token"


def test_relay_owner_authenticator_from_explicit_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit ownerToken config builds a TokenAuthenticator."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    relay = LiveshareRelayService(Context(), {"ownerToken": "configured-token"})
    assert isinstance(relay.app.owner_auth, TokenAuthenticator)
    assert not isinstance(relay.app.owner_auth, DenyAuthenticator)


def test_relay_owner_authenticator_deny_when_no_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No token anywhere -> fail-closed DenyAuthenticator via the creds fallthrough."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    ctx = Context()
    CredentialService(ctx)  # creds present, but no token stored or in env
    relay = LiveshareRelayService(ctx)
    assert isinstance(relay.app.owner_auth, DenyAuthenticator)


def test_owner_credential_none_falls_through_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Creds present but token unset falls through to env, then raises."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "http://127.0.0.1:9")
    # No MAGI_LIVESHARE_OWNER_TOKEN: creds.resolve returns None, then env is None.
    ctx = Context()
    CredentialService(ctx)
    with pytest.raises(ValueError, match="MAGI_LIVESHARE_OWNER_TOKEN"):
        LiveshareOwnerService(ctx, {"relayUrl": "http://127.0.0.1:9"})


def test_owner_env_token_returned_without_creds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No credentials service: the env token is read directly."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("MAGI_LIVESHARE_OWNER_TOKEN", "env-only-token")
    owner = LiveshareOwnerService(Context(), {"relayUrl": "http://127.0.0.1:9"})
    assert owner.operations.owner_token == "env-only-token"


def test_relay_env_token_returned_without_creds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No credentials service: the env token is read directly by the relay."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_LIVESHARE_OWNER_TOKEN", "env-only-token")
    relay = LiveshareRelayService(Context())
    assert isinstance(relay.app.owner_auth, TokenAuthenticator)
