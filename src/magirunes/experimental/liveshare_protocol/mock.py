"""Deterministic identity provider for local runs and probes.

Ports ``packages/experimental/liveshare-protocol/src/identity/mock.ts``.
Not an authentication boundary: it resolves fixed personas from callback codes.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from magirunes.experimental.liveshare_protocol.identity import (
    IdentityActor,
    IdentityAuthorizationRequest,
    IdentityExchangeRequest,
    normalize_identity,
)


@dataclass(frozen=True)
class MockIdentityPersona:
    """One fixed local identity."""

    id: str
    tenant_id: str | None = None
    display_name: str | None = None
    avatar_url: str | None = None


class MockIdentityProvider:
    """Deterministic provider for tests and loopback demos."""

    scopes: tuple[str, ...] = ()

    def __init__(self, provider_id: str, personas: list[MockIdentityPersona]) -> None:
        if provider_id == "":
            raise ValueError("mock identity provider id must not be empty")
        if not personas:
            raise ValueError("mock identity provider requires at least one persona")
        self.id = provider_id
        self.personas = personas

    def authorization_url(self, request: IdentityAuthorizationRequest) -> str:
        """Redirect to the callback with the selected persona code and caller state."""
        selected = request.login_hint or (
            self.personas[0].id if self.personas else None
        )
        if selected is None:
            raise ValueError("mock identity provider has no selectable persona")
        parts = urlsplit(request.redirect_uri)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query.update({"code": selected, "state": request.state})
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
        )

    async def exchange(self, request: IdentityExchangeRequest) -> IdentityActor:
        """Resolve a fixed persona code into a provider-neutral actor."""
        persona = next(
            (item for item in self.personas if item.id == request.code), None
        )
        if persona is None:
            raise ValueError("mock identity callback code is unknown")
        actor = normalize_identity(
            IdentityActor(
                provider_id=self.id,
                subject_id=persona.id,
                tenant_id=persona.tenant_id or "mock",
                display_name=persona.display_name or persona.id,
                avatar_url=persona.avatar_url,
            ),
            "mock",
        )
        if actor is None:
            raise ValueError("mock identity persona id must not be empty")
        return actor  # type: ignore[no-any-return]


__all__ = ["MockIdentityPersona", "MockIdentityProvider"]
