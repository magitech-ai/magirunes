"""Component entry for the owner side of Liveshare."""

from __future__ import annotations

import os
from typing import Any

from animas import Context, Service
from magimoire.credentials.engine import CredentialRef
from magimoire.profiles.launcher import default_home_dir

from magirunes.experimental.liveshare_owner.operations import OwnerShareOperations
from magirunes.experimental.liveshare_owner.relay_client import (
    HttpRelayClient,
    RelayClient,
)


def _resolve_owner_token(ctx: Context, cfg: dict[str, Any]) -> str:
    explicit = cfg.get("ownerToken")
    if isinstance(explicit, str) and explicit:
        return explicit
    creds = ctx.get("credentials", None, strict=False)
    if creds is not None:
        resolved = creds.resolve(CredentialRef("MAGI_LIVESHARE_OWNER_TOKEN"))
        if resolved is not None and resolved.get("value"):
            return str(resolved["value"])
    value = os.environ.get("MAGI_LIVESHARE_OWNER_TOKEN")
    if value:
        return value
    raise ValueError(
        "liveshare-owner is not configured: set the ownerToken config, the "
        "MAGI_LIVESHARE_OWNER_TOKEN credential, or the "
        "MAGI_LIVESHARE_OWNER_TOKEN environment variable"
    )


class LiveshareOwnerService(Service):
    """``ctx.liveshareOwner``: durable share records and relay operations."""

    def __init__(self, ctx: Context, config: dict[str, Any] | None = None) -> None:
        super().__init__(ctx, "liveshareOwner")
        cfg = dict(config or {})
        provided = cfg.get("relayClient")
        client: RelayClient = (
            provided if isinstance(provided, RelayClient) else HttpRelayClient()
        )
        state_path = cfg.get("statePath") or str(
            default_home_dir() / "liveshare-owner-state.json"
        )
        owner_token = _resolve_owner_token(ctx, cfg)  # raises when no token configured
        relay_url = cfg.get("relayUrl") or os.environ.get("MAGI_LIVESHARE_RELAY_URL")
        if not relay_url:
            raise ValueError(
                "liveshare-owner is not configured: set the relayUrl config or the "
                "MAGI_LIVESHARE_RELAY_URL environment variable"
            )
        self.operations = OwnerShareOperations(
            state_path,
            client,
            owner_token,
            relay_url=relay_url,
        )


async def apply(ctx: Context, config: dict[str, Any] | None = None) -> None:
    """Mount the owner share operations on ``ctx.liveshareOwner``."""
    LiveshareOwnerService(ctx, config)


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["LiveshareOwnerService", "apply"]
