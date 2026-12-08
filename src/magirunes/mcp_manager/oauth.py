"""OAuth lifecycle for managed MCP servers.

The authorization transport and credential store are injected, so start,
cancel, sign-out and reconnect are probeable without contacting a provider.
Only status views are safe for a management surface; token values never leave
the credential store.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol

from magirunes.mcp_manager.registry import McpManagerError, McpServerEntry


@dataclass(frozen=True)
class AuthorizationAttempt:
    """One in-flight browser authorization attempt."""

    id: str
    authorization_url: str


class OAuthHost(Protocol):
    """The transport that begins/cancels/exchanges an authorization attempt."""

    async def begin(
        self, server: str, entry: McpServerEntry
    ) -> AuthorizationAttempt: ...

    async def cancel(self, attempt: AuthorizationAttempt) -> None: ...

    async def exchange(
        self, attempt: AuthorizationAttempt, code: str
    ) -> dict[str, Any]: ...

    async def refresh(
        self, server: str, entry: McpServerEntry, refresh_token: str
    ) -> dict[str, Any]: ...


class CredentialStore(Protocol):
    """The slice of the harness credential service the lifecycle needs."""

    def modify_record(
        self,
        key: str,
        mutation: Any,
    ) -> Any: ...


class OAuthManager:
    """Own in-flight attempts and grant status for managed servers."""

    def __init__(self, credentials: CredentialStore, host: OAuthHost) -> None:
        self._credentials = credentials
        self._host = host
        self._attempts: dict[str, AuthorizationAttempt] = {}
        self._errors: dict[str, str] = {}

    def _key(self, server: str, entry: McpServerEntry) -> str:
        if entry.oauth is None:
            raise McpManagerError(server, "has no OAuth configuration")
        return entry.oauth.credential_key

    async def start(self, server: str, entry: McpServerEntry) -> dict[str, Any]:
        """Begin a browser authorization attempt for one server."""
        key = self._key(server, entry)
        previous = self._attempts.get(server)
        if previous is not None:
            await self._host.cancel(previous)
        attempt = await self._host.begin(server, entry)
        self._attempts[server] = attempt
        self._errors.pop(server, None)
        self._credentials.modify_record(
            key,
            lambda current: {
                **(current or {}),
                "kind": "mcp-oauth",
                "server": server,
                "attempt": attempt.id,
                "authorizationUrl": attempt.authorization_url,
            },
        )
        return self.status(server, entry)

    async def cancel(self, server: str, entry: McpServerEntry) -> dict[str, Any]:
        """Cancel an in-flight attempt, keeping any existing grant."""
        self._key(server, entry)
        attempt = self._attempts.pop(server, None)
        if attempt is not None:
            await self._host.cancel(attempt)
        return self.status(server, entry)

    async def complete(
        self, server: str, entry: McpServerEntry, code: str
    ) -> dict[str, Any]:
        """Exchange an authorization code for a grant, stored under the server's key."""
        key = self._key(server, entry)
        attempt = self._attempts.get(server)
        if attempt is None:
            return self.status(server, entry)
        try:
            tokens = await self._host.exchange(attempt, code=code)
        except Exception as error:
            self._attempts.pop(server, None)
            self._errors[server] = str(error) or "Authorization exchange failed"
            return self.status(server, entry)
        self._attempts.pop(server, None)
        self._credentials.modify_record(
            key,
            lambda _current: {
                "kind": "mcp-oauth",
                "server": server,
                **tokens,
            },
        )
        self._errors.pop(server, None)
        return self.status(server, entry)

    async def refresh(self, server: str, entry: McpServerEntry) -> dict[str, Any]:
        """Refresh the stored access token using the stored refresh_token.

        POSTs ``grant_type=refresh_token`` to the token endpoint. On success
        the stored grant is replaced with the new tokens (same credential
        key); on failure the existing grant is preserved and an actionable
        error status is returned.
        """
        key = self._key(server, entry)
        current = self._credentials.modify_record(key, lambda value: value)
        if current is None or not isinstance(current.get("refresh_token"), str):
            self._errors[server] = "refresh token missing"
            return self.status(server, entry)
        try:
            tokens = await self._host.refresh(server, entry, current["refresh_token"])
        except Exception as error:
            self._errors[server] = str(error) or "token refresh failed"
            # Preserve the existing grant on failure.
            return self.status(server, entry)
        self._credentials.modify_record(
            key,
            lambda _current: {
                "kind": "mcp-oauth",
                "server": server,
                **tokens,
            },
        )
        self._errors.pop(server, None)
        return self.status(server, entry)

    async def sign_out(self, server: str, entry: McpServerEntry) -> dict[str, Any]:
        """Delete the local grant; the remote connection stays untouched."""
        key = self._key(server, entry)
        attempt = self._attempts.pop(server, None)
        if attempt is not None:
            await self._host.cancel(attempt)
        self._credentials.modify_record(key, lambda _current: None)
        return self.status(server, entry)

    async def restart(self, server: str, entry: McpServerEntry) -> dict[str, Any]:
        """Cancel any attempt, drop the grant, then begin a fresh attempt."""
        await self.cancel(server, entry)
        await self.sign_out(server, entry)
        return await self.start(server, entry)

    def status(self, server: str, entry: McpServerEntry) -> dict[str, Any]:
        """A redacted view for a management surface."""
        key = self._key(server, entry)
        current = self._credentials.modify_record(key, lambda value: value)
        attempt = self._attempts.get(server)
        if attempt is not None:
            return {
                "server": server,
                "state": "connecting",
                "authorizationUrl": attempt.authorization_url,
                "credentialKey": key,
            }
        if server in self._errors:
            return {
                "server": server,
                "state": "error",
                "message": self._errors[server],
                "credentialKey": key,
            }
        if current is not None and "access_token" in current:
            expires_at = current.get("expires_at")
            if isinstance(expires_at, (int, float)) and expires_at <= int(time.time()):
                return {
                    "server": server,
                    "state": "expired",
                    "credentialKey": key,
                }
            return {"server": server, "state": "connected", "credentialKey": key}
        return {"server": server, "state": "not-connected", "credentialKey": key}


__all__ = ["AuthorizationAttempt", "CredentialStore", "OAuthHost", "OAuthManager"]
