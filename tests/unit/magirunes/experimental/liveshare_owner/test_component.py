"""Component mounting for the owner side of Liveshare."""

from __future__ import annotations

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


async def test_component_defaults() -> None:
    ctx = Context()
    await component.apply(
        ctx, {"statePath": "/tmp/opencode/liveshare-owner-defaults.json"}
    )
    service = ctx.get("liveshareOwner")
    assert service.operations.state.relay_url is None
    assert service.operations.owner_token == ""
