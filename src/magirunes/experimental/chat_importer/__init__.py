"""Import OpenCode and Antigravity sessions into Magimoire workspaces."""

from __future__ import annotations

from .component import apply
from .parsers import (
    ImportedMessage,
    ImportedTranscript,
    list_opencode_sessions,
    parse_antigravity_json,
    parse_antigravity_jsonl,
    parse_opencode_db,
    parse_opencode_json,
)
from .service import ChatImporterService

__all__ = [
    "ChatImporterService",
    "ImportedMessage",
    "ImportedTranscript",
    "apply",
    "list_opencode_sessions",
    "parse_antigravity_json",
    "parse_antigravity_jsonl",
    "parse_opencode_db",
    "parse_opencode_json",
]
