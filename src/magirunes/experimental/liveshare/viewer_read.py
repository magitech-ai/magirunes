# ruff: noqa: E501
"""Owner-side reader for one share's viewer requests.

Ports the viewer-read surface needed by ``relay-authority`` from
``packages/experimental/liveshare/src/host/viewer-read.ts``.

The Python port keeps a minimal interface: only the methods the relay
authority actually calls. A production host would assemble the full viewer
service (lifecycle, fork orchestration, dispatch) and adapt it to this
protocol.
"""

from __future__ import annotations

from typing import Protocol

from magirunes.experimental.liveshare_protocol import ShareRpcActor


class ViewerReadService(Protocol):
    """Host-side reader for one share's viewer requests.

    The Relay forwards each request unread, so this is its only reader on
    the owner side. The reader is assembled from cooperating parts: a
    lifecycle service owns streams, calls, Peers, and lifecycle refusals;
    a fork service owns fork orchestration and branch facts; a dispatch
    service classifies and answers each request.

    Every member is synchronous in the reference, because the lifecycle it
    wraps holds in-memory stream and call tables; only the host's own
    dispatch is asynchronous.
    """

    def close_share(self, share_id: str) -> None:
        """Close all streams and calls for one share."""
        ...

    def recheck_admission(self, share_id: str) -> None:
        """Refresh authoritative admission at request ingress."""
        ...

    def cancel_pending_calls(self, share_id: str) -> None:
        """Cancel pending calls for one share."""
        ...

    def close_viewer_streams(self, share_id: str, viewer: ShareRpcActor) -> int:
        """Close viewer streams for one child of one share, returning how many closed."""
        ...


__all__ = ["ViewerReadService"]
