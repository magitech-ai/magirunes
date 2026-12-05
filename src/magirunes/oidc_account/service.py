"""OIDC relying party with PKCE, refresh and durable credential hydration.

This module is provider-neutral: it speaks standard OIDC discovery,
authorization-code and userinfo endpoints. The Magitech Clerk tenant is one
configuration of it (D-039). Secrets live in the credential record; every
projection returned to a caller is redacted.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx

RECORD_KEY = "oidc-account/magitech"
DEFAULT_SCOPES = ("openid", "profile", "email", "offline_access")
_UPDATED = "oidcAccount/updated"


class OidcAccountError(RuntimeError):
    """A stable, fail-closed error from the account flow."""


class OidcAccountService:
    """One signed-in account bound to durable credentials on ``ctx``."""

    def __init__(
        self,
        ctx: Any,
        *,
        issuer: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        scopes: tuple[str, ...] = DEFAULT_SCOPES,
        timeout_seconds: float = 10.0,
        state_ttl_seconds: float = 600.0,
        credentials: Any = None,
        client: httpx.Client | None = None,
    ) -> None:
        for name, value in (
            ("issuer", issuer),
            ("client_id", client_id),
            ("client_secret", client_secret),
            ("redirect_uri", redirect_uri),
        ):
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be a non-empty string")
        self.ctx = ctx
        self.issuer = issuer.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.scopes = scopes
        self.state_ttl_seconds = state_ttl_seconds
        self.owns_client = client is None
        self.client = (
            client if client is not None else httpx.Client(timeout=timeout_seconds)
        )
        self.credentials = credentials or ctx.get("credentials", None, strict=False)
        if self.credentials is None:
            raise ValueError("oidc-account: the credentials service is not mounted")
        self._discovery: dict[str, Any] | None = None
        self._pending: dict[str, tuple[str, float, bool]] = {}
        self._memory: dict[str, Any] | None = None

    def close(self) -> None:
        """Release the owned HTTP client; injected clients stay with their owner."""
        if self.owns_client:
            self.client.close()

    def _discover(self) -> dict[str, Any]:
        """Fetch and pin the issuer metadata once, failing closed on drift."""
        if self._discovery is not None:
            return self._discovery
        response = self.client.get(f"{self.issuer}/.well-known/openid-configuration")
        if response.status_code != 200:
            raise OidcAccountError(f"discovery returned {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise OidcAccountError("discovery is not valid JSON") from exc
        if not isinstance(payload, dict) or payload.get("issuer") != self.issuer:
            raise OidcAccountError("discovery issuer mismatch")
        for key in (
            "authorization_endpoint",
            "token_endpoint",
            "userinfo_endpoint",
            "jwks_uri",
        ):
            if not isinstance(payload.get(key), str) or not payload[key]:
                raise OidcAccountError(f"discovery missing {key}")
        self._discovery = payload
        return payload

    def authorization_url(self, state: str, remember: bool = True) -> str:
        """Return the issuer's authorize URL, binding ``state`` to a PKCE verifier.

        ``remember`` decides whether the resulting refresh token is written to
        the durable credential store or kept only for this process's lifetime.
        """
        if not isinstance(state, str) or not state:
            raise ValueError("state must be a non-empty string")
        if not isinstance(remember, bool):
            raise ValueError("remember must be a bool")
        discovery = self._discover()
        verifier = secrets.token_urlsafe(32)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        self._pending[state] = (
            verifier,
            time.monotonic() + self.state_ttl_seconds,
            remember,
        )
        return f"{discovery['authorization_endpoint']}?{
            urlencode(
                {
                    'response_type': 'code',
                    'client_id': self.client_id,
                    'redirect_uri': self.redirect_uri,
                    'scope': ' '.join(self.scopes),
                    'state': state,
                    'code_challenge': challenge,
                    'code_challenge_method': 'S256',
                }
            )
        }"

    def _token(self, fields: dict[str, str]) -> dict[str, str]:
        payload = {
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            **fields,
        }
        response = self.client.post(self._discover()["token_endpoint"], data=payload)
        if response.status_code != 200:
            raise OidcAccountError(f"token endpoint returned {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise OidcAccountError("token response is not valid JSON") from exc
        if not isinstance(body, dict) or not isinstance(body.get("access_token"), str):
            raise OidcAccountError("token response missing access_token")
        return {key: value for key, value in body.items() if isinstance(value, str)}

    def _userinfo(self, access_token: str) -> dict[str, Any]:
        response = self.client.get(
            self._discover()["userinfo_endpoint"],
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if response.status_code != 200:
            raise OidcAccountError(f"userinfo returned {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise OidcAccountError("userinfo is not valid JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("sub"), str):
            raise OidcAccountError("userinfo missing sub")
        return {
            "sub": payload["sub"],
            "email": (
                payload.get("email") if isinstance(payload.get("email"), str) else ""
            ),
            "name": payload.get("name") if isinstance(payload.get("name"), str) else "",
            "emailVerified": payload.get("email_verified") is True,
        }

    def _store(
        self, view: dict[str, Any], tokens: dict[str, str], remember: bool
    ) -> None:
        # Access tokens are short-lived; only the refresh token is durable.
        record = {
            "kind": "oidc-account",
            "payload": {
                "view": dict(view),
                "refreshToken": tokens.get("refresh_token", ""),
                "remember": remember,
            },
        }
        if remember:
            self.credentials.modify_record(RECORD_KEY, lambda _: record)
            self._memory = None
        else:
            self.credentials.delete_record(RECORD_KEY)
            self._memory = record
        self.ctx.emit(_UPDATED, dict(view))

    def _record(self) -> dict[str, Any] | None:
        if self._memory is not None:
            return dict(self._memory)
        record = self.credentials.read_record(RECORD_KEY)
        return dict(record) if isinstance(record, dict) else None

    def complete(self, state: str, code: str) -> dict[str, Any]:
        """Exchange a one-time code and persist the redacted account view."""
        pending = self._pending.pop(state, None)
        if pending is None:
            raise OidcAccountError("unknown or replayed state")
        if time.monotonic() > pending[1]:
            raise OidcAccountError("state expired")
        if not isinstance(code, str) or not code:
            raise ValueError("code must be a non-empty string")
        tokens = self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": pending[0],
            }
        )
        view = self._userinfo(tokens["access_token"])
        self._store(view, tokens, pending[2])
        return view

    def refresh(self) -> dict[str, Any]:
        """Refresh tokens in place; a failure preserves the prior record."""
        record = self._record()
        if record is None:
            raise OidcAccountError("no signed-in account")
        payload = record.get("payload")
        token = payload.get("refreshToken") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise OidcAccountError("no refresh token")
        tokens = self._token({"grant_type": "refresh_token", "refresh_token": token})
        tokens.setdefault("refresh_token", token)
        view = self._userinfo(tokens["access_token"])
        remember = (
            bool(payload.get("remember", True)) if isinstance(payload, dict) else True
        )
        self._store(view, tokens, remember)
        return view

    def view(self) -> dict[str, Any] | None:
        """Return a copy of the redacted account projection, if signed in."""
        record = self._record()
        payload = record.get("payload") if isinstance(record, dict) else None
        view = payload.get("view") if isinstance(payload, dict) else None
        return dict(view) if isinstance(view, dict) else None

    def sign_out(self) -> None:
        """Drop both the durable record and the in-memory one."""
        self._memory = None
        self.credentials.delete_record(RECORD_KEY)
        self.ctx.emit(_UPDATED, None)
