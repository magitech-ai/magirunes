"""Owner relay client probed against the real relay app and injected transports."""

from __future__ import annotations

import httpx
import pytest

from magirunes.experimental.liveshare_owner.relay_client import (
    HttpRelayClient,
    RelayClientError,
)
from magirunes.experimental.liveshare_protocol import IdentityTriple
from magirunes.experimental.liveshare_relay.app import LiveshareRelayApp
from magirunes.experimental.liveshare_relay.auth import TokenAuthenticator

OWNER = IdentityTriple("prov", "tenant", "owner")
VIEWER = IdentityTriple("prov", "tenant", "viewer")
RELAY = "https://relay.example"


def relay_client() -> tuple[HttpRelayClient, httpx.AsyncClient]:
    app = LiveshareRelayApp(
        owner_auth=TokenAuthenticator({"owner-token": OWNER}),
        viewer_auth=TokenAuthenticator({"viewer-token": VIEWER}),
        relay_url=RELAY,
    )
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=RELAY)
    return HttpRelayClient(http), http


def mock_client(response: httpx.Response) -> HttpRelayClient:
    return HttpRelayClient(
        httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: response))
    )


async def test_full_relay_contract() -> None:
    client, http = relay_client()
    async with http:
        created = await client.create_share(
            RELAY,
            "owner-token",
            {"session_title": "T", "session_ids": ["s"], "session_mode": "view"},
        )
        share_id = created["shareId"]
        token = created["gatewayToken"]
        state = await client.read_access(RELAY, token, share_id)
        assert state["version"] == 1
        updated = await client.update_share(
            RELAY, "owner-token", share_id, {"allows_fork": True}
        )
        assert updated["revision"] == 2
        await client.delete_share(RELAY, "owner-token", share_id)


async def test_refused_request_raises_with_code() -> None:
    client, http = relay_client()
    async with http:
        with pytest.raises(RelayClientError) as raised:
            await client.create_share(
                RELAY,
                "wrong-token",
                {"session_title": "T", "session_ids": ["s"]},
            )
    assert raised.value.code == "owner-unauthorized"
    assert raised.value.status == 401


async def test_unparseable_response_is_refused() -> None:
    client = mock_client(httpx.Response(200, content=b"not json"))
    with pytest.raises(RelayClientError) as raised:
        await client.read_access(RELAY, "token", "s1")
    assert raised.value.code == "invalid-response"
    await client.close()

    client = mock_client(httpx.Response(200, json=[1, 2]))
    with pytest.raises(RelayClientError):
        await client.update_share(RELAY, "token", "s1", {})
    await client.close()


async def test_error_response_without_json_body() -> None:
    client = mock_client(httpx.Response(500, content=b"broken"))
    with pytest.raises(RelayClientError) as raised:
        await client.delete_share(RELAY, "token", "s1")
    assert raised.value.code == "relay-error"
    assert raised.value.status == 500


async def test_owned_client_lifecycle() -> None:
    client = HttpRelayClient()
    assert client.client is client.client
    await client.close()
    await client.close()
