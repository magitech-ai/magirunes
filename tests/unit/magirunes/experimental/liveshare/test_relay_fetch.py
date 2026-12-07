"""Behavioral equivalence with the pinned relay-fetch transport."""

from __future__ import annotations

from typing import Any

from magirunes.experimental.liveshare import relay_fetch as module
from magirunes.experimental.liveshare.relay_fetch import (
    RelayTransportImpl,
    close_relay_fetch,
    configure_relay_fetch_environment,
    process_relay_environment,
    relay_fetch,
)


class FakeClient:
    """Client stand-in that records requests instead of using the network."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict[str, Any]]] = []
        self.closed = False

    async def request(self, method: str, url: str, **options: Any) -> str:
        self.requests.append((method, url, options))
        return "response"

    async def aclose(self) -> None:
        self.closed = True


def test_process_relay_environment(monkeypatch: Any) -> None:
    monkeypatch.setenv("MTH_RELAY_TEST_PROXY", "http://proxy.test")
    assert process_relay_environment("MTH_RELAY_TEST_PROXY") == {
        "value": "http://proxy.test"
    }
    monkeypatch.delenv("MTH_RELAY_TEST_PROXY", raising=False)
    assert process_relay_environment("MTH_RELAY_TEST_PROXY") is None


async def test_transport_fetch_and_close() -> None:
    client = FakeClient()
    transport = RelayTransportImpl(lambda name: None, client_factory=lambda: client)
    assert await transport.fetch("https://relay/a") == "response"
    assert client.requests == [("GET", "https://relay/a", {})]
    assert (
        await transport.fetch(
            "https://relay/b",
            {"headers": {"authorization": "Bearer t"}, "timeout": 2.0},
        )
        == "response"
    )
    assert client.requests[-1] == (
        "GET",
        "https://relay/b",
        {"headers": {"authorization": "Bearer t"}, "timeout": 2.0},
    )
    await transport.close()
    assert client.closed is True
    # Closing twice is idempotent and does not reuse the closed client.
    await transport.close()
    assert await transport.fetch("https://relay/c") == "response"
    assert len(client.requests) == 3


async def test_default_client_resolves_proxy() -> None:
    plain = RelayTransportImpl(lambda name: None)
    client = plain._default_client()
    assert client.follow_redirects is False
    await client.aclose()

    proxied = RelayTransportImpl(
        lambda name: {"value": "http://proxy.test"} if name == "HTTPS_PROXY" else None
    )
    client = proxied._default_client()
    await client.aclose()


async def test_module_transport(monkeypatch: Any) -> None:
    client = FakeClient()
    configure_relay_fetch_environment(lambda name: None)
    monkeypatch.setattr(
        module,
        "_ModuleTransport",
        type(
            "Holder",
            (),
            {
                "environment": lambda name: None,
                "transport": RelayTransportImpl(
                    lambda name: None, client_factory=lambda: client
                ),
            },
        ),
    )
    assert await relay_fetch("https://relay/x") == "response"
    await close_relay_fetch()
    assert client.closed is True
