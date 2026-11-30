"""Managed MCP server registry and OAuth lifecycle.

General, provider-neutral seam: connectors register thin entries; the manager
owns credential-key isolation, authorization lifecycle and management views.
"""

from __future__ import annotations

from mth_components.mcp_manager.component import ManagedMcpService, apply
from mth_components.mcp_manager.oauth import (
    AuthorizationAttempt,
    OAuthHost,
    OAuthManager,
)
from mth_components.mcp_manager.registry import (
    ManagedMcpRegistry,
    McpManagerError,
    McpOAuthConfig,
    McpServerEntry,
)

__all__ = [
    "AuthorizationAttempt",
    "ManagedMcpRegistry",
    "ManagedMcpService",
    "McpManagerError",
    "McpOAuthConfig",
    "McpServerEntry",
    "OAuthHost",
    "OAuthManager",
    "apply",
]
