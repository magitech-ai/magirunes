"""Read budgets shared by the owner host and the served viewer page.

Ports ``packages/experimental/liveshare/src/read-budgets.ts``.

One viewer read travels owner host → Relay → page, and each hop may hold it for
its own bounded time. The numbers form one ordering: the owner's hold is the
shortest, the Relay gives up before the page does, and the page's budget stays
above both. Inverting it turns a healthy read into an opaque ``signal timed out``
in the page instead of the clean answer the inner hop would have sent.
"""

from __future__ import annotations

# Longest wait one ``stream-next`` poll holds before it reports a retryable wait.
#
# A poll that returns ``pending`` costs one round trip, so this stays short enough
# that several polls fit inside the Relay's budget for the same read.
STREAM_POLL_HOLD_MS = 10_000

# Most stream values one ``stream-next`` answer carries.
#
# A page applies one answer per round trip; draining what the stream has queued
# bounds the cost of a burst without touching the hold a poll uses when nothing is
# queued.
STREAM_BATCH_MAX = 64

# How long one ``stream-next`` answer waits for a value already queued behind its
# first one. Paid only after a value arrived, and only while the stream keeps
# answering.
STREAM_BATCH_WINDOW_MS = 4

# Slack a held poll may spend beyond its own hold before the host calls itself the
# slow hop.
STREAM_POLL_SLACK_MS = 2_000

# Per-read budget of the viewer page, which must exceed every budget the read can
# meet on its way out.
VIEWER_READ_TIMEOUT_MS = 25_000


__all__ = [
    "STREAM_BATCH_MAX",
    "STREAM_BATCH_WINDOW_MS",
    "STREAM_POLL_HOLD_MS",
    "STREAM_POLL_SLACK_MS",
    "VIEWER_READ_TIMEOUT_MS",
]
