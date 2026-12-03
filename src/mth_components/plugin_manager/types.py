"""Domain vocabulary and stable failures for Python/uv profile plugin management."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

PLUGIN_MANAGER_ERROR_CODES = (
    "PLUGIN_MANAGER_PROFILE_READ_FAILED",
    "PLUGIN_MANAGER_UNAVAILABLE",
)

MANAGEMENT_ERROR_CODES = (
    "management-required",
    "unaddressable",
    "unknown-plugin",
    "invalid-spec",
    "already-installed",
    "not-bundle",
    "not-removable",
    "incompatible-version",
    "operation-error",
)

INSTALL_FAILURE_KINDS = (
    "uv-missing",
    "timeout",
    "not-found",
    "network",
    "permission",
    "operation-error",
)

Application = Literal[
    "applied", "restart-required", "overridden", "failed", "cancelled"
]
Stage = Literal["install", "enable", "remove"]
ReadOnlyReason = Literal["management-required", "unaddressable"]


class PluginManagerError(Exception):
    """A typed plugin-management failure with a stable code."""

    name = "PluginManagerError"

    def __init__(
        self, message: str, code: str, cause: BaseException | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.__cause__ = cause


class InvalidInstallSpecError(Exception):
    """A Python/uv plugin spec refused before any install starts."""

    name = "InvalidInstallSpecError"

    def __init__(self, spec: str, reason: str) -> None:
        super().__init__(f"plugin-manager: {reason}: {spec}")
        self.spec = spec
        self.reason = reason


class RemoteError(Exception):
    """A typed remote-facing failure with a stable code and details."""

    name = "RemoteError"

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details


class ManagementFailure(Exception):  # noqa: N818
    """An expected refusal reported through a ChangeResult rather than thrown."""

    def __init__(
        self,
        code: str,
        diagnostic: str | None = None,
    ) -> None:
        super().__init__(diagnostic or code)
        self.code = code
        self.diagnostic = diagnostic


class ManagementErrorDict(TypedDict, total=False):
    code: str
    diagnostic: str


class PackageResultDict(TypedDict, total=False):
    exitCode: int
    output: str
    kind: str
    timedOut: bool


class ChangeResultDict(TypedDict, total=False):
    changed: bool
    application: Application
    restartReason: str
    stage: Stage
    target: str
    enabled: bool
    removed: bool
    error: ManagementErrorDict
    packageResult: PackageResultDict
    bundle: str
    version: str


class PluginInfo(TypedDict, total=False):
    entryId: str
    moduleName: str
    enabled: bool
    phase: str | None
    patchId: str
    readOnlyReason: ReadOnlyReason


class BundleInfo(TypedDict, total=False):
    name: str
    title: str
    version: str
    description: str
    kind: str
    official: bool
    optional: bool
    experimental: bool
    listedByDefault: bool
    installed: bool
    enabled: bool
    removable: bool
    availability: Literal["installation", "profile", "missing"]
    state: str
    source: str
    error: ManagementErrorDict


def management_error(error: BaseException) -> ManagementErrorDict:
    """Keep expected codes; report anything else as an operation error."""
    if isinstance(error, ManagementFailure):
        result: ManagementErrorDict = {"code": error.code}
        if error.diagnostic is not None:
            result["diagnostic"] = error.diagnostic
        return result
    return {"code": "operation-error", "diagnostic": str(error)}
