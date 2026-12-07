"""Behavioral equivalence with the pinned Liveshare identity protocol tests."""

from __future__ import annotations

import pytest

from magirunes.experimental.liveshare_protocol import (
    IDENTITY_TENANT_PLACEHOLDER,
    VIEWER_STATE_REACH,
    IdentityActor,
    IdentityTriple,
    identity_from_key,
    identity_key_of,
    normalize_identity,
    require_identity_tenant,
)
from magirunes.experimental.liveshare_protocol.identity import (
    IdentityAuthorizationRequest,
    IdentityExchangeRequest,
)
from magirunes.experimental.liveshare_protocol.mock import (
    MockIdentityPersona,
    MockIdentityProvider,
)


def actor() -> IdentityActor:
    return IdentityActor("example", "tenant/a", "user:one", "Alice")


def test_identity_keys() -> None:
    assert identity_key_of(actor()) == "example:tenant%2Fa:user%3Aone"
    assert identity_key_of(
        IdentityTriple("example", "tenant/a", "user:one")
    ) == identity_key_of(actor())
    assert identity_from_key(identity_key_of(actor())) == IdentityTriple(
        "example", "tenant/a", "user:one"
    )
    assert identity_from_key("example:only-two") is None
    assert identity_from_key("example:%E0%A4%A:user") is None
    assert identity_key_of(IdentityTriple("example", "", "user")) == "example::user"
    assert identity_from_key("example::user") is None
    assert IDENTITY_TENANT_PLACEHOLDER == "default"


def test_normalization() -> None:
    assert normalize_identity(
        IdentityActor("example", "", "user", "A")
    ) == IdentityActor("example", "default", "user", "A")
    assert normalize_identity(actor()) == actor()
    assert normalize_identity(IdentityActor("", "", "user", "A")) is None
    assert normalize_identity(IdentityActor("example", "", "", "A")) is None
    assert normalize_identity(IdentityActor("example", "", "user", "A"), "") is None
    assert normalize_identity(
        IdentityActor("example", "", "user", "A"), "tenant-b"
    ) == IdentityActor("example", "tenant-b", "user", "A")


def test_require_tenant() -> None:
    assert require_identity_tenant(actor()) == actor()
    assert require_identity_tenant(IdentityActor("example", "", "user", "A")) is None
    assert require_identity_tenant(IdentityActor("", "tenant-a", "user", "A")) is None
    assert (
        require_identity_tenant(IdentityActor("example", "tenant-a", "", "A")) is None
    )


def test_viewer_states() -> None:
    assert VIEWER_STATE_REACH == {
        "share-not-found": "terminal",
        "share-stopped": "terminal",
        "share-expired": "terminal",
        "owner-offline": "retryable",
        "sign-in-expired": "terminal",
        "access-denied": "terminal",
        "relay-unreachable": "retryable",
    }


def personas() -> list[MockIdentityPersona]:
    return [
        MockIdentityPersona(
            "alice", "tenant-a", "Alice", "https://avatar.example/alice.png"
        ),
        MockIdentityPersona("bob"),
    ]


def test_mock_validation() -> None:
    with pytest.raises(ValueError, match="id must not be empty"):
        MockIdentityProvider("", personas())
    with pytest.raises(ValueError, match="at least one persona"):
        MockIdentityProvider("mock", [])
    assert MockIdentityProvider("mock", personas()).scopes == ()


def test_mock_authorization_url() -> None:
    provider = MockIdentityProvider("mock", personas())
    url = provider.authorization_url(
        IdentityAuthorizationRequest(
            state="state-7",
            redirect_uri="https://relay.example/__liveshare/auth/callback?existing=1",
            login_hint="bob",
        )
    )
    assert (
        url
        == "https://relay.example/__liveshare/auth/callback?existing=1&code=bob&state=state-7"
    )
    other = provider.authorization_url(
        IdentityAuthorizationRequest(
            state="state-8",
            redirect_uri="https://relay.example/callback",
        )
    )
    assert "code=alice" in other
    empty = MockIdentityProvider("mock", personas())
    empty.personas.clear()
    with pytest.raises(ValueError, match="no selectable persona"):
        empty.authorization_url(
            IdentityAuthorizationRequest("s", "https://relay.example/callback")
        )


@pytest.mark.asyncio
async def test_mock_exchange() -> None:
    provider = MockIdentityProvider("mock", personas())
    assert await provider.exchange(
        IdentityExchangeRequest("alice", "https://x")
    ) == IdentityActor(
        "mock",
        "tenant-a",
        "alice",
        "Alice",
        "https://avatar.example/alice.png",
    )
    assert await provider.exchange(
        IdentityExchangeRequest("bob", "https://x")
    ) == IdentityActor(
        "mock",
        "mock",
        "bob",
        "bob",
    )
    with pytest.raises(ValueError, match="code is unknown"):
        await provider.exchange(IdentityExchangeRequest("nobody", "https://x"))
    empty = MockIdentityProvider("mock", [MockIdentityPersona("")])
    with pytest.raises(ValueError, match="persona id must not be empty"):
        await empty.exchange(IdentityExchangeRequest("", "https://x"))
