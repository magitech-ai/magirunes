"""Tool-call timeout policy guardrail component package."""

from __future__ import annotations

from magirunes.guards.timeout_policy.component import apply
from magirunes.guards.timeout_policy.policy import TOOL_TIMEOUT, TimeoutPolicy

__all__ = [
    "TOOL_TIMEOUT",
    "TimeoutPolicy",
    "apply",
]
