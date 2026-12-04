"""Animas component entry point for the opt-in OIDC account provider."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from animas import Context

from mth_components.oidc_account.service import OidcAccountService

_CONFIG_ATTR = "_oidc_account_config"
_DEFAULT_SCOPES = ("openid", "profile", "email", "offline_access")
_KEYS = ("issuer", "client_id", "client_secret", "redirect_uri")


async def apply(
    ctx: Context,
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount ``ctx.oidcAccount``; reloads reuse the first mount's config.

    Animas calls a component fiber with ``(ctx, config)`` when the entry point
    accepts a second positional parameter, and with just ``(ctx)`` on reload.
    Storing the first config on the context keeps both paths mounted.
    """
    supplied = dict(config) if isinstance(config, Mapping) else dict(kwargs)
    present = tuple(supplied.get(key) for key in _KEYS)
    if all(value is None for value in present):
        stored = getattr(ctx, _CONFIG_ATTR, None)
        if not isinstance(stored, dict):
            raise ValueError("oidc-account: no OIDC configuration is available")
        supplied = dict(stored)
    elif any(value is None for value in present):
        raise ValueError("oidc-account: incomplete OIDC configuration")
    else:
        setattr(ctx, _CONFIG_ATTR, dict(supplied))

    service = OidcAccountService(
        ctx,
        issuer=str(supplied["issuer"]),
        client_id=str(supplied["client_id"]),
        client_secret=str(supplied["client_secret"]),
        redirect_uri=str(supplied["redirect_uri"]),
        scopes=supplied.get("scopes", _DEFAULT_SCOPES),
        timeout_seconds=supplied.get("timeout_seconds", 10.0),
        state_ttl_seconds=supplied.get("state_ttl_seconds", 600.0),
    )
    release = ctx.provide("oidcAccount", service)
    ctx.effect(lambda: release)


apply.inject = ["credentials"]  # type: ignore[attr-defined]
