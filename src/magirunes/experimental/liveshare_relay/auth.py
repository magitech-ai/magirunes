"""Pluggable authentication for the relay's two doors.

The owner door manages shares; the viewer door reads them. Neither trusts an
identity supplied in a request body: the authenticator is the only source of an
identity, and a missing or bad credential reads as no identity at all.
"""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from magirunes.experimental.liveshare_protocol.identity import IdentityTriple
from magirunes.experimental.liveshare_relay.types import ShareRecord, gateway_token_hash


@runtime_checkable
class Authenticator(Protocol):
    """Resolve one request's credential to an authenticated identity."""

    async def authenticate(
        self, headers: Mapping[str, str]
    ) -> IdentityTriple | None: ...


class DenyAuthenticator:
    """Fail-closed authenticator: no request has an identity."""

    async def authenticate(self, headers: Mapping[str, str]) -> IdentityTriple | None:
        return None


class TokenAuthenticator:
    """Map bearer tokens to identities supplied by the deployment.

    Comparison is constant-time, and no token value appears in an error or a
    response. A deployment replaces this with its own OAuth or SSO adapter.
    """

    def __init__(self, tokens: Mapping[str, IdentityTriple]) -> None:
        self._tokens = dict(tokens)

    async def authenticate(self, headers: Mapping[str, str]) -> IdentityTriple | None:
        authorization = headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            return None
        presented = authorization[len("Bearer ") :]
        for token, identity in self._tokens.items():
            if hmac.compare_digest(token, presented):
                return identity
        return None


def gateway_token_matches(share: ShareRecord, headers: Mapping[str, str]) -> bool:
    """Whether a request carries the one gateway token minted for this share."""
    authorization = headers.get("authorization", "")
    if not authorization.startswith("Bearer "):
        return False
    presented = authorization[len("Bearer ") :]
    return hmac.compare_digest(
        share["gateway_token_hash"], gateway_token_hash(presented)
    )


__all__ = [
    "Authenticator",
    "DenyAuthenticator",
    "TokenAuthenticator",
    "gateway_token_matches",
]
