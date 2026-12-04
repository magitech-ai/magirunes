"""Independent OTLP reporting channels for feedback-authorized telemetry."""

from __future__ import annotations

from magirunes.otel.event_log import EventLogReporter
from magirunes.otel.service import OtelService
from magirunes.otel.session_log import (
    SESSION_LOG_MAX_REQUEST_BYTES,
    SessionLogReporter,
    resolve_session_log_limits,
)
from magirunes.otel.transport import Cancellation, LogExporter

__all__ = [
    "SESSION_LOG_MAX_REQUEST_BYTES",
    "Cancellation",
    "EventLogReporter",
    "LogExporter",
    "OtelService",
    "SessionLogReporter",
    "resolve_session_log_limits",
]
