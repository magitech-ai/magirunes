"""Component entry for the owner side of Liveshare."""

from __future__ import annotations

from typing import Any

from animas import Context, Service

from magirunes.experimental.liveshare_owner.operations import OwnerShareOperations
from magirunes.experimental.liveshare_owner.relay_client import (
    HttpRelayClient,
    RelayClient,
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
        self.operations = OwnerShareOperations(
            cfg.get("statePath", "liveshare-owner-state.json"),
            client,
            str(cfg.get("ownerToken", "")),
            relay_url=cfg.get("relayUrl"),
        )


async def apply(ctx: Context, config: dict[str, Any] | None = None) -> None:
    """Mount the owner share operations on ``ctx.liveshareOwner``."""
    LiveshareOwnerService(ctx, config)


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["LiveshareOwnerService", "apply"]
