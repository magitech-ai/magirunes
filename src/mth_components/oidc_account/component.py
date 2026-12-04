"""Animas component entry point for the opt-in OIDC account provider."""

from __future__ import annotations

from typing import Any

from animas import Context

from mth_components.oidc_account.service import OidcAccountService


async def apply(
    ctx: Context,
    *,
    issuer: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    scopes: tuple[str, ...] = ("openid", "profile", "email", "offline_access"),
    timeout_seconds: float = 10.0,
    state_ttl_seconds: float = 600.0,
    **kwargs: Any,
) -> None:
    """Mount ``ctx.oidcAccount`` with explicit relying-party configuration."""
    del kwargs
    service = OidcAccountService(
        ctx,
        issuer=issuer,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scopes=scopes,
        timeout_seconds=timeout_seconds,
        state_ttl_seconds=state_ttl_seconds,
    )
    release = ctx.provide("oidcAccount", service)
    ctx.effect(lambda: release)


apply.inject = ["credentials"]  # type: ignore[attr-defined]
