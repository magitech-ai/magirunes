"""Credential authorization component."""

from __future__ import annotations

from magirunes.authorization.service import (
    AUTHORIZATION_SETTLED,
    AuthorizationDeclinedError,
    AuthorizationError,
    AuthorizationService,
)

__all__ = [
    "AUTHORIZATION_SETTLED",
    "AuthorizationDeclinedError",
    "AuthorizationError",
    "AuthorizationService",
]
