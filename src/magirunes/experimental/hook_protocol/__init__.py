"""Magitech-native declarative hook protocol (shell + Jev-gate rules)."""

from __future__ import annotations

from .component import apply
from .jev_hook import JevHook, execute_jev_hook
from .service import HookDef, HookProtocolService, HookSet
from .shell_hook import ShellHook, execute_shell_hook
from .types import HookPoint

__all__ = [
    "HookDef",
    "HookPoint",
    "HookProtocolService",
    "HookSet",
    "JevHook",
    "ShellHook",
    "apply",
    "execute_jev_hook",
    "execute_shell_hook",
]
