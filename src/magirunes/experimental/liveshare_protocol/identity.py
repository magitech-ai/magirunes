"""Provider-neutral viewer identity and canonical ACL keys.

Ports ``packages/experimental/liveshare-protocol/src/identity/{types,keys}.ts``
from the pinned dsh reference.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Protocol
from urllib.parse import quote, unquote

IDENTITY_TENANT_PLACEHOLDER = "default"
_BAD_ESCAPE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_ENCODE_SAFE = "!~*'()-._"


@dataclass(frozen=True)
class IdentityTriple:
    """Provider, tenant and subject triple identifying one person."""

    provider_id: str
    tenant_id: str
    subject_id: str


@dataclass(frozen=True)
class IdentityActor(IdentityTriple):
    """A resolved viewer identity with presentation-only fields."""

    display_name: str
    avatar_url: str | None = None


@dataclass(frozen=True)
class IdentityAuthorizationRequest:
    """Facts needed to build one provider authorization redirect."""

    state: str
    redirect_uri: str
    scopes: tuple[str, ...] = ()
    login_hint: str | None = None


@dataclass(frozen=True)
class IdentityExchangeRequest:
    """Facts needed to exchange a provider callback code."""

    code: str
    redirect_uri: str


class IdentityProvider(Protocol):
    """Generic browser OAuth contract a deployment's identity adapter implements."""

    id: str
    scopes: tuple[str, ...]

    def authorization_url(self, request: IdentityAuthorizationRequest) -> str: ...

    async def exchange(self, request: IdentityExchangeRequest) -> IdentityActor: ...


def identity_key_of(identity: IdentityTriple) -> str:
    """Build the canonical, percent-encoded ACL key for one identity."""
    return ":".join(
        quote(value, safe=_ENCODE_SAFE)
        for value in (
            identity.provider_id,
            identity.tenant_id,
            identity.subject_id,
        )
    )


def identity_from_key(key: str) -> IdentityTriple | None:
    """Parse a canonical key, or None when it is not canonical."""
    parts = key.split(":")
    if len(parts) != 3 or any(_BAD_ESCAPE.search(part) for part in parts):
        return None
    provider_id, tenant_id, subject_id = (unquote(part) for part in parts)
    if not provider_id or not tenant_id or not subject_id:
        return None
    return IdentityTriple(provider_id, tenant_id, subject_id)


def normalize_identity(
    identity: Any,
    tenant_fallback: str = IDENTITY_TENANT_PLACEHOLDER,
) -> Any | None:
    """Fill the tenant placeholder only for a provider that issued none."""
    if identity.provider_id == "" or identity.subject_id == "":
        return None
    if identity.tenant_id != "":
        return identity
    if tenant_fallback == "":
        return None
    return replace(identity, tenant_id=tenant_fallback)


def require_identity_tenant(identity: Any) -> Any | None:
    """Validate an adapter whose provider must issue a tenant id."""
    return (
        None
        if not identity.provider_id or not identity.tenant_id or not identity.subject_id
        else identity
    )


__all__ = [
    "IDENTITY_TENANT_PLACEHOLDER",
    "IdentityActor",
    "IdentityAuthorizationRequest",
    "IdentityExchangeRequest",
    "IdentityProvider",
    "IdentityTriple",
    "identity_from_key",
    "identity_key_of",
    "normalize_identity",
    "require_identity_tenant",
]
