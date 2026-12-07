"""Compatibility shim; see magirunes.experimental.liveshare."""

from __future__ import annotations

from magirunes.experimental.liveshare import (
    PAGE_WIDE_REFUSALS,
    SESSION_MODES,
    read_access,
    read_offered_plugins,
    read_plugin_access,
    read_session_mode,
    read_viewer_capabilities,
    read_viewer_policies,
    read_viewer_state,
)

__all__ = [
    "PAGE_WIDE_REFUSALS",
    "SESSION_MODES",
    "read_access",
    "read_offered_plugins",
    "read_plugin_access",
    "read_session_mode",
    "read_viewer_capabilities",
    "read_viewer_policies",
    "read_viewer_state",
]
