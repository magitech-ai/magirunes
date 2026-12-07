"""Live ``OwnerGateway`` bridging Magimoire ``Session`` events to Liveshare viewers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from animas import Context
from magimoire.session.store import Session

from magirunes.experimental.liveshare_protocol import identity_key_of
from magirunes.experimental.liveshare_protocol.identity import IdentityTriple

DEFAULT_POLL_TIMEOUT_SECONDS = 0.05
DEFAULT_MAX_STREAM_BATCH = 32


def _serialize_event(event: Any) -> dict[str, Any]:
    return {
        "seq": getattr(event, "seq", 0),
        "type": getattr(event, "type", ""),
        "payload": dict(getattr(event, "payload", {}) or {}),
    }


class SessionOwnerGateway:
    """``OwnerGateway`` that streams live Magimoire session events over a relay."""

    def __init__(
        self,
        ctx: Context | None = None,
        *,
        poll_timeout_seconds: float = DEFAULT_POLL_TIMEOUT_SECONDS,
        max_batch: int = DEFAULT_MAX_STREAM_BATCH,
    ) -> None:
        self._ctx = ctx
        self._poll_timeout = poll_timeout_seconds
        self._max_batch = max_batch
        self._shares: dict[str, Session] = {}
        self._streams: dict[tuple[str, str, int], asyncio.Queue[dict[str, Any]]] = {}
        self._unsub: Callable[[], Any] | None = (
            ctx.on("session/event", self._on_session_event) if ctx is not None else None
        )

    def bind_share(self, share_id: str, session: Session) -> None:
        """Bind *share_id* to live *session* for viewer reads and streaming."""
        self._shares[share_id] = session

    def unbind_share(self, share_id: str) -> None:
        """Remove *share_id* binding and drop its active viewer streams."""
        self._shares.pop(share_id, None)
        stale = [key for key in self._streams if key[0] == share_id]
        for key in stale:
            self._streams.pop(key, None)

    def close(self) -> None:
        """Detach session listener and clear all bindings and viewer streams."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        self._shares.clear()
        self._streams.clear()

    def _on_session_event(self, session: Session, event: Any) -> None:
        serialized = _serialize_event(event)
        for (share_id, _viewer_key, _stream_id), queue in list(self._streams.items()):
            if self._shares.get(share_id) is session:
                queue.put_nowait(serialized)

    async def dispatch(
        self,
        share_id: str,
        viewer: IdentityTriple,
        body: dict[str, Any],
    ) -> tuple[int, Any]:
        """Handle one relay-forwarded viewer request for *share_id*."""
        session = self._shares.get(share_id)
        if session is None:
            return 404, {"error": "share-not-bound"}

        op = body.get("op")
        viewer_key = identity_key_of(viewer)

        if op == "call":
            return 200, {
                "sessionId": session.session_id,
                "eventCount": len(session.events),
                "events": [_serialize_event(ev) for ev in session.events],
            }

        if op == "stream-open":
            stream_id = int(body.get("id", 1))
            payload = body.get("payload")
            from_seq = (
                int(payload.get("fromSeq", 0)) if isinstance(payload, dict) else 0
            )
            queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
            for ev in session.events:
                if ev.seq >= from_seq:
                    queue.put_nowait(_serialize_event(ev))
            self._streams[(share_id, viewer_key, stream_id)] = queue
            return 200, {
                "kind": "opened",
                "streamId": stream_id,
                "sessionId": session.session_id,
            }

        if op == "stream-next":
            stream_id = int(body.get("id", 1))
            queue_opt = self._streams.get((share_id, viewer_key, stream_id))
            if queue_opt is None:
                return 404, {"kind": "closed", "reason": "unknown-stream"}
            try:
                first = await asyncio.wait_for(
                    queue_opt.get(), timeout=self._poll_timeout
                )
            except TimeoutError:
                return 200, {"kind": "wait"}
            batch = [first]
            while len(batch) < self._max_batch and not queue_opt.empty():
                batch.append(queue_opt.get_nowait())
            return 200, {"kind": "values", "values": batch}

        if op == "stream-cancel":
            stream_id = int(body.get("id", 1))
            self._streams.pop((share_id, viewer_key, stream_id), None)
            return 200, {"kind": "closed"}

        return 400, {"error": f"unsupported op: {op}"}


__all__ = [
    "DEFAULT_MAX_STREAM_BATCH",
    "DEFAULT_POLL_TIMEOUT_SECONDS",
    "SessionOwnerGateway",
]
