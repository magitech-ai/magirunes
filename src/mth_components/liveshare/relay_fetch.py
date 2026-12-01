"""Relay HTTP calls over a connection owned by one share host.

Ports ``packages/experimental/liveshare/src/host/relay-fetch.ts``.

The TypeScript reference owns an undici route dispatcher and an HTTP/2 idle
guard. The Python port owns one lazily-created ``httpx.AsyncClient`` per
transport and resolves the process proxy policy when that client is first
needed. The client factory is injectable so the transport is probeable
without a Relay.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any, Protocol

import httpx

# Lookup shape the proxy policy resolves from.
RelayEnvironment = Callable[[str], dict[str, str] | None]

# Build the client one transport will own. Injectable so probes need no network.
ClientFactory = Callable[[], httpx.AsyncClient]


class RelayFetch(Protocol):
    """Send one Relay request."""

    async def __call__(
        self, url: str, init: dict[str, Any] | None = None
    ) -> httpx.Response: ...


class RelayTransport(Protocol):
    """One host-owned Relay transport and the connection pool it must close."""

    async def fetch(
        self, url: str, init: dict[str, Any] | None = None
    ) -> httpx.Response: ...

    async def close(self) -> None: ...


def process_relay_environment(name: str) -> dict[str, str] | None:
    """Resolve one proxy setting from the process environment.

    @param name - environment variable name.
    @returns the value in the proxy lookup shape, or None when absent.
    """
    value = os.environ.get(name)
    if value is None:
        return None
    return {"value": value}


class RelayTransportImpl:
    """One Relay transport whose client is created on first use."""

    def __init__(
        self,
        environment: RelayEnvironment,
        client_factory: ClientFactory | None = None,
    ) -> None:
        self._environment = environment
        self._client_factory = client_factory
        self._client: httpx.AsyncClient | None = None

    def _default_client(self) -> httpx.AsyncClient:
        """Build the client this transport owns, honouring the proxy lookup."""
        proxy = self._environment("HTTPS_PROXY") or self._environment("HTTP_PROXY")
        return httpx.AsyncClient(
            proxy=proxy["value"] if proxy is not None else None,
            follow_redirects=False,
        )

    def _client_for_request(self) -> httpx.AsyncClient:
        if self._client is None:
            factory = self._client_factory or self._default_client
            self._client = factory()
        return self._client

    async def fetch(
        self, url: str, init: dict[str, Any] | None = None
    ) -> httpx.Response:
        options = init or {}
        request_options: dict[str, Any] = {}
        if "headers" in options:
            request_options["headers"] = options["headers"]
        if "timeout" in options:
            request_options["timeout"] = options["timeout"]
        return await self._client_for_request().request(
            "GET", str(url), **request_options
        )

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()


class _ModuleTransport:
    """The module-level transport and the environment it was built from."""

    environment: RelayEnvironment = process_relay_environment
    transport: RelayTransport = RelayTransportImpl(environment)


def configure_relay_fetch_environment(lookup: RelayEnvironment) -> None:
    """Resolve the module-level transport through another environment lookup.

    @param lookup - proxy lookup, usually a launcher snapshot.
    """
    _ModuleTransport.environment = lookup
    _ModuleTransport.transport = RelayTransportImpl(lookup)


async def relay_fetch(url: str, init: dict[str, Any] | None = None) -> httpx.Response:
    """Send one Relay request over the module-level transport.

    @param url - absolute Relay URL.
    @param init - request options.
    @returns the Relay response.
    """
    return await _ModuleTransport.transport.fetch(url, init)


async def close_relay_fetch() -> None:
    """Close the module-level transport, if it has a pool."""
    await _ModuleTransport.transport.close()
    _ModuleTransport.transport = RelayTransportImpl(_ModuleTransport.environment)


__all__ = [
    "ClientFactory",
    "RelayEnvironment",
    "RelayFetch",
    "RelayTransport",
    "RelayTransportImpl",
    "close_relay_fetch",
    "configure_relay_fetch_environment",
    "process_relay_environment",
    "relay_fetch",
]
