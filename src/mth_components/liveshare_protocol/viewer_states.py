"""The vocabulary of conditions a viewer read can end in.

Ports ``packages/experimental/liveshare-protocol/src/viewer-states.ts``.
One name per condition, paired with its retry decision.
"""

from __future__ import annotations

VIEWER_STATE_REACH: dict[str, str] = {
    "share-not-found": "terminal",
    "share-stopped": "terminal",
    "share-expired": "terminal",
    "owner-offline": "retryable",
    "sign-in-expired": "terminal",
    "access-denied": "terminal",
    "relay-unreachable": "retryable",
}

__all__ = ["VIEWER_STATE_REACH"]
