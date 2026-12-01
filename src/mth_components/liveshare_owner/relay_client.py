"""HTTP client for the owner's side of the relay contract.

The transport is injectable, so owner operations can be probed against the real
relay app over an ASGI transport without contacting a network.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import httpx


class RelayClientError(Exception):
    """The relay refused or could not serve one owner request."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(f"relay request failed ({code}, HTTP {status})")
        self.code = code
        self.status = status


@runtime_checkable
class RelayClient(Protocol):
    """The relay operations an owner host needs."""

    async def create_share(
        self, relay: str, owner_token: str, fields: dict[str, Any]
    ) -> dict[str, Any]: ...

    async def update_share(
        self, relay: str, owner_token: str, share_id: str, fields: dict[str, Any]
    ) -> dict[str, Any]: ...

    async def delete_share(
        self, relay: str, owner_token: str, share_id: str
    ) -> None: ...

    async def read_access(
        self, relay: str, gateway_token: str, share_id: str
    ) -> dict[str, Any]: ...


def _payload(response: httpx.Response) -> dict[str, Any]:
    if not 200 <= response.status_code < 300:
        try:
            body = response.json()
        except ValueError:
            body = {}
        code = (
            body.get("error", "relay-error")
            if isinstance(body, dict)
            else "relay-error"
        )
        raise RelayClientError(str(code), response.status_code)
    if response.status_code == 204 or not response.content:
        return {}
    try:
        data = response.json()
    except ValueError:
        raise RelayClientError("invalid-response", response.status_code) from None
    if not isinstance(data, dict):
        raise RelayClientError("invalid-response", response.status_code)
    return data


class HttpRelayClient:
    """Relay client over an injectable httpx client."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._owns_client = client is None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(follow_redirects=False)
        return self._client

    async def close(self) -> None:
        """Close a client this instance owns."""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def create_share(
        self, relay: str, owner_token: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        response = await self.client.post(
            f"{relay}/__liveshare/shares",
            json=fields,
            headers={"authorization": f"Bearer {owner_token}"},
        )
        return _payload(response)

    async def update_share(
        self, relay: str, owner_token: str, share_id: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        response = await self.client.patch(
            f"{relay}/__liveshare/shares/{share_id}",
            json=fields,
            headers={"authorization": f"Bearer {owner_token}"},
        )
        return _payload(response)

    async def delete_share(self, relay: str, owner_token: str, share_id: str) -> None:
        response = await self.client.delete(
            f"{relay}/__liveshare/shares/{share_id}",
            headers={"authorization": f"Bearer {owner_token}"},
        )
        _payload(response)

    async def read_access(
        self, relay: str, gateway_token: str, share_id: str
    ) -> dict[str, Any]:
        response = await self.client.get(
            f"{relay}/__liveshare/requests",
            params={"shareId": share_id},
            headers={"authorization": f"Bearer {gateway_token}"},
        )
        return _payload(response)


__all__ = ["HttpRelayClient", "RelayClient", "RelayClientError"]
