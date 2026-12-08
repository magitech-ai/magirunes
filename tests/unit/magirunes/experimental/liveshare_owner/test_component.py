"""Component mounting for the owner side of Liveshare."""

from __future__ import annotations

import pytest
from animas import Context

from magirunes.experimental.liveshare_owner import LiveshareOwnerService, component


async def test_component_mount() -> None:
    ctx = Context()
    await component.apply(
        ctx,
        {
            "statePath": "/tmp/opencode/liveshare-owner-component-test.json",
            "ownerToken": "owner-token",
            "relayUrl": "https://relay.example/",
        },
    )
    service = ctx.get("liveshareOwner")
    assert isinstance(service, LiveshareOwnerService)
    assert service.operations.state.relay_url == "https://relay.example"


async def test_component_defaults_require_token_and_relay_url() -> None:
    """Missing owner token or relay URL raises an actionable config error."""
    # No token, no relay URL.
    with pytest.raises(ValueError, match="MAGI_LIVESHARE_OWNER_TOKEN"):
        await component.apply(
            Context(), {"statePath": "/tmp/opencode/liveshare-owner-no-token.json"}
        )
    # Token present, no relay URL.
    with pytest.raises(ValueError, match="MAGI_LIVESHARE_RELAY_URL"):
        await component.apply(
            Context(),
            {
                "statePath": "/tmp/opencode/liveshare-owner-no-relay.json",
                "ownerToken": "owner-token",
            },
        )
    # Relay URL present, no token.
    with pytest.raises(ValueError, match="MAGI_LIVESHARE_OWNER_TOKEN"):
        await component.apply(
            Context(),
            {
                "statePath": "/tmp/opencode/liveshare-owner-no-token-2.json",
                "relayUrl": "https://relay.example/",
            },
        )
