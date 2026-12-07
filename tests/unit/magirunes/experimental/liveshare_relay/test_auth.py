"""Relay authentication seams."""

from __future__ import annotations

from magirunes.experimental.liveshare_protocol import IdentityTriple
from magirunes.experimental.liveshare_relay.auth import (
    DenyAuthenticator,
    TokenAuthenticator,
    gateway_token_matches,
)
from magirunes.experimental.liveshare_relay.types import ShareRecord, gateway_token_hash


def identity() -> IdentityTriple:
    return IdentityTriple("prov", "tenant", "sub")


def share() -> ShareRecord:
    return {
        "share_id": "s1",
        "owner_key": "prov:tenant:owner",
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


async def test_token_authenticator() -> None:
    auth = TokenAuthenticator({"owner-token": identity()})
    assert (
        await auth.authenticate({"authorization": "Bearer owner-token"}) == identity()
    )
    assert await auth.authenticate({"authorization": "Bearer other"}) is None
    assert await auth.authenticate({"authorization": "owner-token"}) is None
    assert await auth.authenticate({}) is None


async def test_deny_authenticator() -> None:
    assert await DenyAuthenticator().authenticate({"authorization": "Bearer x"}) is None


def test_gateway_token_match() -> None:
    assert (
        gateway_token_matches(share(), {"authorization": "Bearer gateway-token"})
        is True
    )
    assert gateway_token_matches(share(), {"authorization": "Bearer wrong"}) is False
    assert gateway_token_matches(share(), {"authorization": "gateway-token"}) is False
    assert gateway_token_matches(share(), {}) is False
