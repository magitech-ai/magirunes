"""OpenTelemetry bridge component package."""

from magirunes.bridges.otel.component import apply
from magirunes.bridges.otel.tracer import OtelTracerService, SpanRecord

__all__ = [
    "OtelTracerService",
    "SpanRecord",
    "apply",
]
