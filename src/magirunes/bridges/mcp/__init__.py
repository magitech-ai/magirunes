"""Model Context Protocol (MCP) bridge package for Magitech Harness."""

from __future__ import annotations

from magirunes.bridges.mcp.client import McpClient
from magirunes.bridges.mcp.protocol import (
    JsonRpcError,
    JsonRpcMessage,
    JsonRpcNotification,
    JsonRpcRequest,
    JsonRpcResponse,
)
from magirunes.bridges.mcp.service import McpBridgeService
from magirunes.bridges.mcp.transport import (
    McpTransport,
    SseTransport,
    StdioTransport,
)

__all__ = [
    "JsonRpcError",
    "JsonRpcMessage",
    "JsonRpcNotification",
    "JsonRpcRequest",
    "JsonRpcResponse",
    "McpBridgeService",
    "McpClient",
    "McpTransport",
    "SseTransport",
    "StdioTransport",
]
