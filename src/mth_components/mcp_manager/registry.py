"""Managed MCP server registry.

Generalisation of the pinned ``dsh-mcp-manager`` registry: a named set of
server entries with optional per-server OAuth. Credential keys are unique per
server, so a reinstalled connector can reuse its grant without another server
claiming it. Nothing here contacts a network.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse


class McpManagerError(ValueError):
    """A caller-correctable registry validation failure."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


@dataclass(frozen=True)
class McpOAuthConfig:
    """Per-server OAuth declaration; the authorization host resolves the rest."""

    credential_key: str

    def __post_init__(self) -> None:
        parts = self.credential_key.split("/")
        if len(parts) != 2 or not all(part.strip() for part in parts):
            raise McpManagerError("oauth.credentialKey", "must be an <owner>/<id> key")


@dataclass(frozen=True)
class McpServerEntry:
    """One managed server entry (flat like the reference's schema)."""

    transport: Literal["stdio", "streamable-http"]
    oauth: McpOAuthConfig | None = None
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    cwd: str = ""
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    tool_loading: Literal["on-demand", "eager"] = "on-demand"

    def validate(self, path: str = "entry") -> None:
        """Validate transport-specific fields before registration."""
        if self.tool_loading not in ("on-demand", "eager"):
            raise McpManagerError(
                f"{path}.toolLoading", 'must be "on-demand" or "eager"'
            )
        if self.oauth is not None and self.transport != "streamable-http":
            raise McpManagerError(f"{path}.oauth", "requires streamable-http")
        if self.transport == "streamable-http":
            if self.command or self.args or self.env or self.cwd:
                raise McpManagerError(
                    f"{path}.transport", "streamable-http rejects stdio fields"
                )
            try:
                parsed = urlparse(self.url)
            except ValueError as error:
                raise McpManagerError(
                    f"{path}.url", "must be an absolute http(s) URL"
                ) from error
            if parsed.scheme not in ("https", "http") or not parsed.netloc:
                raise McpManagerError(f"{path}.url", "must be an absolute http(s) URL")
            if parsed.username or parsed.password:
                raise McpManagerError(f"{path}.url", "must not contain credentials")
        elif self.transport == "stdio":
            if self.url or self.headers:
                raise McpManagerError(f"{path}.transport", "stdio rejects HTTP fields")
            if not self.command or any(
                "\x00" in value for value in (self.command, *self.args)
            ):
                raise McpManagerError(
                    f"{path}.command",
                    "must be a non-empty command without control characters",
                )
        else:
            raise McpManagerError(
                f"{path}.transport", 'must be "stdio" or "streamable-http"'
            )

    def public_view(self) -> dict[str, Any]:
        """A management-surface view with no secrets or environment values."""
        return {
            "transport": self.transport,
            "oauth": {"credentialKey": self.oauth.credential_key}
            if self.oauth
            else None,
            "toolLoading": self.tool_loading,
            "url": self.url if self.transport == "streamable-http" else "",
            "command": self.command if self.transport == "stdio" else "",
        }


class ManagedMcpRegistry:
    """Name-to-entry registry with stable, effect-scoped registrations."""

    def __init__(
        self, effect: Callable[[Callable[[], Any]], Any] | None = None
    ) -> None:
        self._entries: dict[str, McpServerEntry] = {}
        self._effect = effect
        self._disposers: dict[str, Any] = {}

    @staticmethod
    def validate(entries: dict[str, McpServerEntry]) -> None:
        """Validate names, transports and unique credential keys as a set."""
        keys: set[str] = set()
        for name, entry in entries.items():
            if not name or name.strip() != name:
                raise McpManagerError("name", "must be a non-blank trimmed string")
            if not isinstance(entry, McpServerEntry):
                raise McpManagerError(name, "must be an McpServerEntry")
            entry.validate(name)
            if entry.oauth is not None:
                if entry.oauth.credential_key in keys:
                    raise McpManagerError(
                        f"{name}.oauth.credentialKey",
                        "already assigned to another server",
                    )
                keys.add(entry.oauth.credential_key)

    def register(self, name: str, entry: McpServerEntry) -> Callable[[], None]:
        """Register one server; returns an idempotent disposer."""
        if name in self._entries:
            raise McpManagerError(name, "is already configured or registered")
        updated = {**self._entries, name: entry}
        self.validate(updated)
        self._entries = updated

        def dispose() -> None:
            if self._entries.get(name) is entry:
                self._entries = {
                    key: value for key, value in self._entries.items() if key != name
                }
            self._disposers.pop(name, None)

        if self._effect is not None:
            self._disposers[name] = self._effect(lambda: dispose)
        return dispose

    def get(self, name: str) -> McpServerEntry:
        """Return one registered entry or raise a lookup error."""
        if name not in self._entries:
            raise McpManagerError(name, "is not registered")
        return self._entries[name]

    def has(self, name: str) -> bool:
        """Whether a name is registered."""
        return name in self._entries

    def names(self) -> list[str]:
        """Registered server names in insertion order."""
        return list(self._entries)

    def views(self) -> list[dict[str, Any]]:
        """Management-surface views for all registered servers."""
        return [
            {"name": name, **entry.public_view()}
            for name, entry in self._entries.items()
        ]

    def with_oauth(self) -> list[str]:
        """Names whose entries declare OAuth."""
        return [
            name for name, entry in self._entries.items() if entry.oauth is not None
        ]


__all__ = [
    "ManagedMcpRegistry",
    "McpManagerError",
    "McpOAuthConfig",
    "McpServerEntry",
]
