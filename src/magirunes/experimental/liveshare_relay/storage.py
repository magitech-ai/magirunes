"""Share storage for the relay, with an in-memory default and a durable JSON backend.

Every write commits a whole versioned document with an atomic replace, so a reader
never sees a half-written share. Storage is a seam: a deployment may replace it
with a database without changing the relay's admission or routing rules.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from magirunes.experimental.liveshare_relay.types import ShareRecord


@runtime_checkable
class RelayStorage(Protocol):
    """Where the relay keeps its shares."""

    async def put(self, share: ShareRecord) -> None:
        """Insert or replace one share."""
        ...

    async def get(self, share_id: str) -> ShareRecord | None:
        """Read one share, or None when the relay does not hold it."""
        ...

    async def delete(self, share_id: str) -> None:
        """Remove one share."""
        ...

    async def all(self) -> list[ShareRecord]:
        """Every share the relay holds, in insertion order."""
        ...


class InMemoryRelayStorage:
    """Storage for probes and single-process deployments."""

    def __init__(self) -> None:
        self._shares: dict[str, ShareRecord] = {}

    async def put(self, share: ShareRecord) -> None:
        self._shares[share["share_id"]] = share

    async def get(self, share_id: str) -> ShareRecord | None:
        return self._shares.get(share_id)

    async def delete(self, share_id: str) -> None:
        self._shares.pop(share_id, None)

    async def all(self) -> list[ShareRecord]:
        return list(self._shares.values())


class JsonFileRelayStorage:
    """Durable storage in one versioned JSON document."""

    VERSION = 1

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._shares: dict[str, ShareRecord] = {}
        self._lock = asyncio.Lock()
        if self.path.is_file():
            loaded = self._read()
            self._shares = {share["share_id"]: share for share in loaded}

    def _read(self) -> list[ShareRecord]:
        try:
            document: Any = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(document, dict) or document.get("version") != self.VERSION:
            return []
        shares = document.get("shares")
        if not isinstance(shares, list):
            return []
        return [share for share in shares if isinstance(share, dict)]  # type: ignore[misc]

    def _write(self) -> None:
        document = {"version": self.VERSION, "shares": list(self._shares.values())}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(
            dir=self.path.parent,
            prefix=f".{self.path.name}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(document, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            Path(name).replace(self.path)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise

    async def put(self, share: ShareRecord) -> None:
        async with self._lock:
            self._shares[share["share_id"]] = share
            self._write()

    async def get(self, share_id: str) -> ShareRecord | None:
        return self._shares.get(share_id)

    async def delete(self, share_id: str) -> None:
        async with self._lock:
            self._shares.pop(share_id, None)
            self._write()

    async def all(self) -> list[ShareRecord]:
        return list(self._shares.values())


__all__ = ["InMemoryRelayStorage", "JsonFileRelayStorage", "RelayStorage"]
