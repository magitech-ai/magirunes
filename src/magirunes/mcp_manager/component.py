"""Animas component entry for the managed MCP registry and OAuth lifecycle."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import time
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
from animas import Context, Service

from magirunes.mcp_manager.oauth import AuthorizationAttempt, OAuthHost, OAuthManager
from magirunes.mcp_manager.registry import (
    ManagedMcpRegistry,
    McpManagerError,
    McpServerEntry,
)


def _code_verifier() -> str:
    """Generate a PKCE code verifier (RFC 7636)."""
    return (
        base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    )


def _code_challenge(verifier: str) -> str:
    """Derive the S256 code challenge from a PKCE code verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _token_url_from_authorize(authorize_url: str) -> str:
    """Derive the token endpoint from an authorize URL.

    Replaces a trailing ``/authorize`` path segment with ``/token``; any other
    shape appends ``/token`` to the path. Query strings and fragments are
    dropped: they belong to the authorize request, not the token request. No
    divergent config name is invented: the token endpoint is always derived
    from the configured authorize URL.
    """
    parsed = urlparse(authorize_url)
    path = parsed.path
    if path.endswith("/authorize"):
        path = path[: -len("authorize")] + "token"
    else:
        path = (path.rstrip("/") or "") + "/token"
    return parsed._replace(path=path, query="", fragment="").geturl()


def _parse_token_response(response: httpx.Response) -> dict[str, Any]:
    """Parse one token-endpoint response into stored credential fields.

    Raises ``McpManagerError`` on HTTP errors (with provider
    ``error``/``error_description`` surfaced), non-JSON bodies, or responses
    lacking ``access_token``.
    """
    if response.status_code >= 400:
        detail = f"token endpoint returned HTTP {response.status_code}"
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            error = body.get("error")
            description = body.get("error_description")
            if isinstance(description, str) and description:
                detail = f"{detail}: {description}"
            elif isinstance(error, str) and error:
                detail = f"{detail}: {error}"
        raise McpManagerError("oauth", detail)
    try:
        tokens = response.json()
    except ValueError:
        raise McpManagerError("oauth", "invalid token JSON") from None
    if not isinstance(tokens, dict) or not isinstance(tokens.get("access_token"), str):
        raise McpManagerError("oauth", "token response missing access_token")
    expires_in = tokens.get("expires_in")
    result: dict[str, Any] = {
        "access_token": tokens["access_token"],
        "token_type": tokens.get("token_type", "bearer"),
        **(
            {"refresh_token": tokens["refresh_token"]}
            if isinstance(tokens.get("refresh_token"), str)
            else {}
        ),
        **(
            {"expires_in": tokens["expires_in"]}
            if isinstance(expires_in, (int, float))
            else {}
        ),
    }
    if isinstance(expires_in, (int, float)):
        result["expires_at"] = int(time.time() + expires_in)
    return result


class DeclarativeOAuthHost:
    """YAML-configurable OAuth host built from declarative profile settings.

    Performs the real authorization-code token exchange against the token
    endpoint derived from the configured authorize URL. The HTTP client is
    injectable so probes can mock the transport without contacting a provider.

    Limitations documented here (not deferred work):
    - Public-client only: no ``client_id``/``client_secret`` is sent, so
      confidential-client providers are deferred (see magirunes#151).
    - PKCE verifier held in-memory only (``_pending``): a process restart
      between ``begin()`` and the OAuth callback loses the verifier and the
      exchange fails with "unknown or cancelled authorization attempt".
    """

    def __init__(
        self,
        *,
        redirect_uri: str,
        authorize_url_template: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.redirect_uri = redirect_uri
        self.authorize_url_template = authorize_url_template
        self._http_client = http_client or httpx.AsyncClient()
        self._pending: dict[str, dict[str, Any]] = {}

    def _token_url(self, authorize_url: str) -> str:
        return _token_url_from_authorize(authorize_url)

    async def begin(self, server: str, entry: McpServerEntry) -> AuthorizationAttempt:
        attempt_id = f"oauth-{secrets.token_hex(8)}"
        base_url = self.authorize_url_template or (
            entry.url.rstrip("/") + "/oauth/authorize" if entry.url else ""
        )
        if not base_url:
            raise McpManagerError(
                server, "server entry requires a URL to begin OAuth authorization"
            )
        code_verifier = _code_verifier()
        code_challenge = _code_challenge(code_verifier)
        query = urlencode(
            {
                "state": attempt_id,
                "redirect_uri": self.redirect_uri,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        url = f"{base_url}?{query}"
        self._pending[attempt_id] = {
            "server": server,
            "redirect_uri": self.redirect_uri,
            "token_url": self._token_url(base_url),
            "code_verifier": code_verifier,
        }
        return AuthorizationAttempt(id=attempt_id, authorization_url=url)

    async def cancel(self, attempt: AuthorizationAttempt) -> None:
        self._pending.pop(attempt.id, None)

    async def exchange(
        self, attempt: AuthorizationAttempt, code: str
    ) -> dict[str, Any]:
        """Exchange one authorization code for tokens at the token endpoint.

        Returns the credential fields (``access_token``, optional
        ``refresh_token``/``expires_in``/``token_type``) the manager stores
        under the server's credential key.
        """
        pending = self._pending.pop(attempt.id, None)
        if pending is None:
            raise McpManagerError(
                "oauth", f"unknown or cancelled authorization attempt {attempt.id}"
            )
        data: dict[str, Any] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending["redirect_uri"],
            "code_verifier": pending["code_verifier"],
        }
        response = await self._http_client.post(
            pending["token_url"],
            data=data,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        return _parse_token_response(response)

    async def refresh(
        self, server: str, entry: McpServerEntry, refresh_token: str
    ) -> dict[str, Any]:
        """Refresh one access token using the stored refresh_token.

        POSTs ``grant_type=refresh_token`` to the token endpoint derived from
        the configured authorize URL (public-client only: no client
        credentials). Returns the credential fields the manager stores under
        the server's credential key.
        """
        base_url = self.authorize_url_template or (
            entry.url.rstrip("/") + "/oauth/authorize" if entry.url else ""
        )
        if not base_url:
            raise McpManagerError(
                server, "server entry requires a URL to refresh OAuth grant"
            )
        response = await self._http_client.post(
            self._token_url(base_url),
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        return _parse_token_response(response)


class ManagedMcpService(Service):
    """``ctx.mcpManager``: registry plus optional OAuth lifecycle."""

    def __init__(self, ctx: Context, config: dict[str, Any] | None = None) -> None:
        super().__init__(ctx, "mcpManager")
        cfg = dict(config or {})
        self.registry = ManagedMcpRegistry(effect=ctx.effect)
        self.oauth: OAuthManager | None = None
        credentials = ctx.get("credentials", None, strict=False)
        host: OAuthHost | None = cfg.get("oauthHost")
        oauth_cfg = cfg.get("oauth")
        redirect_uri = (
            oauth_cfg.get("redirectUri")
            if isinstance(oauth_cfg, dict)
            else cfg.get("oauthRedirectUri")
        ) or os.environ.get("MAGI_MCP_OAUTH_REDIRECT_URL")
        # Configure-time failure: oauth is configured but no credentials
        # service is mounted, so grants could never be stored.
        oauth_configured = host is not None or isinstance(redirect_uri, str)
        if oauth_configured and credentials is None:
            raise McpManagerError(
                "oauth", "oauth is configured but no credentials service is mounted"
            )
        if (
            host is None
            and credentials is not None
            and isinstance(redirect_uri, str)
            and redirect_uri.strip()
        ):
            authorize_tpl = (
                oauth_cfg.get("authorizeUrl") if isinstance(oauth_cfg, dict) else None
            )
            host = DeclarativeOAuthHost(
                redirect_uri=redirect_uri.strip(),
                authorize_url_template=(
                    str(authorize_tpl).strip()
                    if isinstance(authorize_tpl, str) and authorize_tpl.strip()
                    else None
                ),
            )
        if host is not None:
            self.oauth = OAuthManager(credentials, host)  # credentials not None here
        self.tool_loading_default = cfg.get("toolLoading", "on-demand")

    def register(self, name: str, entry: McpServerEntry) -> Any:
        """Register a server entry; returns a disposer."""
        return self.registry.register(name, entry)

    def entries(self) -> list[dict[str, Any]]:
        """Management-surface view of all registered servers."""
        return self.registry.views()

    def require_oauth(self) -> OAuthManager:
        """Return the OAuth lifecycle or explain why it is unavailable."""
        if self.oauth is None:
            raise McpManagerError(
                "oauth", "requires an oauthHost or oauth.redirectUri and credentials"
            )
        return self.oauth


async def apply(ctx: Context, config: dict[str, Any] | None = None) -> None:
    """Mount the managed MCP registry on ``ctx.mcpManager``."""
    ManagedMcpService(ctx, config)


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["DeclarativeOAuthHost", "ManagedMcpService", "apply"]
