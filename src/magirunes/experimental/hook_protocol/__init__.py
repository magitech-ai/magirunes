"""Magitech-native declarative hook protocol (shell + Jev-gate rules)."""

from __future__ import annotations

from .component import apply
from .service import (
    HookDef,
    HookProtocolService,
    HookSet,
    JevHook,
    ShellHook,
)

__all__ = [
    "HookDef",
    "HookProtocolService",
    "HookSet",
    "JevHook",
    "ShellHook",
    "apply",
]
