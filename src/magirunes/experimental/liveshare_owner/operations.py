"""Owner share operations: the relay call, the local record, and the owed deletion.

Every operation writes local state before it contacts the relay where the write is
not reversible: a removed share leaves an owed deletion until the relay confirms it.
A restart replays that deletion instead of leaving a share published forever.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from magirunes.experimental.liveshare.owner_types import OwnerShare
from magirunes.experimental.liveshare_owner.persistence import (
    LoadedOwnerState,
    PendingRelayRemoval,
    load_owner_state,
    normalize_relay_url,
    write_owner_state,
)
from magirunes.experimental.liveshare_owner.relay_client import (
    RelayClient,
    RelayClientError,
)
from magirunes.experimental.liveshare_relay.types import now_iso, validate_share_fields


class OwnerOperationError(Exception):
    """An owner operation cannot be carried out."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class OwnerShareOperations:
    """Create, update, remove and re-read the shares this host publishes."""

    def __init__(
        self,
        path: str | Path,
        client: RelayClient,
        owner_token: str,
        *,
        relay_url: str | None = None,
    ) -> None:
        self.state: LoadedOwnerState = load_owner_state(path)
        self.path = Path(path)
        self.client = client
        self.owner_token = owner_token
        if relay_url is not None:
            self.state.relay_url = normalize_relay_url(relay_url)

    @property
    def relay(self) -> str:
        if self.state.relay_url is None:
            raise OwnerOperationError("relay-url-required")
        return self.state.relay_url

    async def _save(self) -> None:
        await write_owner_state(
            self.path,
            self.state.relay_url,
            self.state.instance_id,
            self.state.shares,
            self.state.pending_removals,
        )

    async def create(self, body: dict[str, Any]) -> OwnerShare:
        """Publish one share and keep its gateway token locally."""
        fields = validate_share_fields(body, creating=True)
        result = await self.client.create_share(self.relay, self.owner_token, fields)
        share_id = result.get("shareId")
        token = result.get("gatewayToken")
        if not isinstance(share_id, str) or not share_id:
            raise OwnerOperationError("relay-response-missing-share-id")
        if not isinstance(token, str) or not token:
            raise OwnerOperationError("relay-response-missing-token")
        share: OwnerShare = {
            "share_id": share_id,
            "session_ids": fields["session_ids"],
            "session_title": fields["session_title"],
            "access_mode": fields["access_mode"],
            "link": str(result.get("link", "")),
            "relay": self.relay,
            "gateway_token": token,
            "allowed_subject_ids": fields["allowed_subject_ids"],
            "access": None,
            "revision": 1,
            "created_at": now_iso(),
            "expires_at": fields["expires_at"],
            "allows_fork": fields["allows_fork"],
            "session_mode": fields["session_mode"],
            "viewer_plugins": None,
            "viewer_plugin_access": None,
            "online": False,
        }
        self.state.shares[share_id] = share
        await self._save()
        return share

    async def update(self, share_id: str, body: dict[str, Any]) -> OwnerShare:
        """Change one share's published fields and revision."""
        share = self.state.shares.get(share_id)
        if share is None:
            raise OwnerOperationError("share-not-found")
        fields = validate_share_fields(body, creating=False)
        response = await self.client.update_share(
            self.relay, self.owner_token, share_id, fields
        )
        revision = response.get("revision", share["revision"] + 1)
        updated = cast(
            OwnerShare,
            {
                **share,
                **fields,
                "revision": revision
                if isinstance(revision, int)
                else share["revision"] + 1,
            },
        )
        self.state.shares[share_id] = updated
        await self._save()
        return updated

    async def remove(self, share_id: str) -> bool:
        """Stop one share locally and owe the relay a deletion until it answers."""
        share = self.state.shares.get(share_id)
        if share is None:
            raise OwnerOperationError("share-not-found")
        owed: PendingRelayRemoval = {
            "relay": share["relay"],
            "share_id": share_id,
            "gateway_token": share["gateway_token"],
        }
        self.state.pending_removals[share_id] = owed
        self.state.shares.pop(share_id, None)
        await self._save()
        try:
            await self.client.delete_share(owed["relay"], self.owner_token, share_id)
        except RelayClientError as error:
            if error.status != 404:
                return False
        self.state.pending_removals.pop(share_id, None)
        await self._save()
        return True

    async def drain_pending_removals(self) -> int:
        """Retry deletions owed to the relay after an unreachable moment."""
        delivered = 0
        for share_id, owed in list(self.state.pending_removals.items()):
            try:
                await self.client.delete_share(
                    owed["relay"], self.owner_token, share_id
                )
            except RelayClientError as error:
                if error.status != 404:
                    continue
            self.state.pending_removals.pop(share_id, None)
            delivered += 1
        if delivered:
            await self._save()
        return delivered

    async def read_access(self, share_id: str) -> dict[str, Any]:
        """Read one share's authority from its relay through the gateway token."""
        share = self.state.shares.get(share_id)
        if share is None:
            raise OwnerOperationError("share-not-found")
        return await self.client.read_access(
            share["relay"], share["gateway_token"], share_id
        )


__all__ = ["OwnerOperationError", "OwnerShareOperations"]
