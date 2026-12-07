"""Read-only parsers for OpenCode and Antigravity session exports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote


@dataclass(frozen=True)
class ImportedMessage:
    """Normalized chat message imported from an external agent session."""

    role: Literal["user", "assistant"]
    text: str
    provider: str = "imported"
    model: str = "unknown"
    message_id: str | None = None


@dataclass(frozen=True)
class ImportedTranscript:
    """Normalized external session transcript ready for Magimoire ingestion."""

    source: Literal["opencode", "antigravity"]
    external_id: str
    title: str | None = None
    directory: str | None = None
    messages: list[ImportedMessage] = field(default_factory=list)


def _open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    resolved = db_path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"SQLite database not found: {resolved}")
    uri = f"file:{quote(str(resolved))}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _extract_opencode_text(parts: list[Mapping[str, Any]]) -> str:
    chunks: list[str] = []
    for part in parts:
        if part.get("type") == "text":
            text = part.get("text")
            if isinstance(text, str) and text.strip():
                chunks.append(text)
    return "\n".join(chunks).strip()


def _opencode_provider_model(info: Mapping[str, Any]) -> tuple[str, str]:
    model_obj = info.get("model")
    if isinstance(model_obj, Mapping):
        provider = str(model_obj.get("providerID") or "opencode")
        model = str(model_obj.get("modelID") or "unknown")
        return provider, model
    provider = str(info.get("providerID") or "opencode")
    model = str(info.get("modelID") or "unknown")
    return provider, model


def list_opencode_sessions(db_path: str | Path) -> list[dict[str, Any]]:
    """List sessions stored in an OpenCode SQLite database (read-only)."""
    conn = _open_readonly_sqlite(Path(db_path))
    try:
        rows = conn.execute(
            "SELECT id, title, directory, time_created, time_updated "
            "FROM session ORDER BY time_updated DESC, id ASC"
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": str(row[0]),
            "title": str(row[1]) if row[1] is not None else None,
            "directory": str(row[2]) if row[2] is not None else None,
            "time_created": row[3],
            "time_updated": row[4],
        }
        for row in rows
    ]


def parse_opencode_db(
    db_path: str | Path, session_id: str | None = None
) -> ImportedTranscript:
    """Parse one OpenCode session from ``opencode.db`` (read-only)."""
    conn = _open_readonly_sqlite(Path(db_path))
    try:
        if session_id is not None:
            row = conn.execute(
                "SELECT id, title, directory FROM session WHERE id = ?",
                (session_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id, title, directory FROM session "
                "ORDER BY time_updated DESC, id ASC LIMIT 1"
            ).fetchone()
        if row is None:
            raise ValueError(f"OpenCode session not found: {session_id or '<latest>'}")
        sid, title, directory = str(row[0]), row[1], row[2]
        msg_rows = conn.execute(
            "SELECT id, data FROM message WHERE session_id = ? "
            "ORDER BY time_created ASC, id ASC",
            (sid,),
        ).fetchall()
        part_rows = conn.execute(
            "SELECT message_id, data FROM part WHERE session_id = ? "
            "ORDER BY time_created ASC, id ASC",
            (sid,),
        ).fetchall()
    finally:
        conn.close()

    parts_by_msg: dict[str, list[Mapping[str, Any]]] = {}
    for msg_id, raw_part in part_rows:
        parsed_part = json.loads(raw_part)
        if isinstance(parsed_part, Mapping):
            parts_by_msg.setdefault(str(msg_id), []).append(parsed_part)

    messages: list[ImportedMessage] = []
    for msg_id, raw_msg in msg_rows:
        info = json.loads(raw_msg)
        if not isinstance(info, Mapping):
            continue
        role = info.get("role")
        if role not in ("user", "assistant"):
            continue
        text = _extract_opencode_text(parts_by_msg.get(str(msg_id), []))
        if not text:
            continue
        provider, model = _opencode_provider_model(info)
        messages.append(
            ImportedMessage(
                role=role,
                text=text,
                provider=provider,
                model=model,
                message_id=str(msg_id),
            )
        )

    return ImportedTranscript(
        source="opencode",
        external_id=sid,
        title=str(title) if title else None,
        directory=str(directory) if directory else None,
        messages=messages,
    )


def parse_opencode_json(path: str | Path) -> ImportedTranscript:
    """Parse an ``opencode session export`` JSON file."""
    file_path = Path(path).expanduser().resolve()
    data = json.loads(file_path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError("OpenCode export JSON must be an object")
    raw_info = data.get("info")
    info: Mapping[str, Any] = raw_info if isinstance(raw_info, Mapping) else {}
    sid = str(info.get("id") or file_path.stem)
    title = str(info["title"]) if info.get("title") else None
    directory = str(info["directory"]) if info.get("directory") else None

    messages: list[ImportedMessage] = []
    for entry in data.get("messages", ()):
        if not isinstance(entry, Mapping):
            continue
        raw_msg_info = entry.get("info")
        msg_info: Mapping[str, Any] = (
            raw_msg_info if isinstance(raw_msg_info, Mapping) else {}
        )
        role = msg_info.get("role")
        if role not in ("user", "assistant"):
            continue
        raw_parts = [p for p in entry.get("parts", ()) if isinstance(p, Mapping)]
        text = _extract_opencode_text(raw_parts)
        if not text:
            continue
        provider, model = _opencode_provider_model(msg_info)
        messages.append(
            ImportedMessage(
                role=role,
                text=text,
                provider=provider,
                model=model,
                message_id=str(msg_info["id"]) if msg_info.get("id") else None,
            )
        )

    return ImportedTranscript(
        source="opencode",
        external_id=sid,
        title=title,
        directory=directory,
        messages=messages,
    )


def _extract_step_text(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        parts = [
            str(item["text"])
            for item in raw
            if isinstance(item, Mapping)
            and item.get("type") == "text"
            and isinstance(item.get("text"), str)
        ]
        return "\n".join(parts).strip()
    return ""


def _parse_antigravity_step(step: Mapping[str, Any]) -> ImportedMessage | None:
    source = str(step.get("source") or "").upper()
    step_type = str(step.get("type") or "").upper()
    role_raw = str(step.get("role") or "").lower()
    text = _extract_step_text(step.get("content"))
    if not text:
        return None
    if source == "USER_EXPLICIT" or step_type == "USER_INPUT" or role_raw == "user":
        return ImportedMessage(role="user", text=text, provider="antigravity")
    if (
        source == "MODEL" and step_type in {"PLANNER_RESPONSE", "ASSISTANT_MESSAGE", ""}
    ) or role_raw == "assistant":
        model = str(step.get("model") or "antigravity")
        return ImportedMessage(
            role="assistant",
            text=text,
            provider="antigravity",
            model=model,
        )
    return None


def parse_antigravity_jsonl(
    path: str | Path,
    *,
    session_id: str | None = None,
    title: str | None = None,
) -> ImportedTranscript:
    """Parse an Antigravity ACP ``transcript.jsonl`` file."""
    file_path = Path(path).expanduser().resolve()
    messages: list[ImportedMessage] = []
    for raw_line in file_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        item = json.loads(line)
        if not isinstance(item, Mapping):
            continue
        msg = _parse_antigravity_step(item)
        if msg is not None:
            messages.append(msg)
    return ImportedTranscript(
        source="antigravity",
        external_id=session_id or file_path.stem,
        title=title,
        messages=messages,
    )


def parse_antigravity_json(path: str | Path) -> ImportedTranscript:
    """Parse an exported Antigravity conversation JSON document."""
    file_path = Path(path).expanduser().resolve()
    data = json.loads(file_path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError("Antigravity export JSON must be an object")
    sid = str(data.get("conversation_id") or data.get("id") or file_path.stem)
    title = str(data["title"]) if data.get("title") else None
    directory = str(data["workspace"]) if data.get("workspace") else None
    raw_items = data.get("steps") if "steps" in data else data.get("messages", ())
    items = raw_items if isinstance(raw_items, list) else []
    messages: list[ImportedMessage] = []
    for item in items:
        if isinstance(item, Mapping):
            msg = _parse_antigravity_step(item)
            if msg is not None:
                messages.append(msg)
    return ImportedTranscript(
        source="antigravity",
        external_id=sid,
        title=title,
        directory=directory,
        messages=messages,
    )


__all__ = [
    "ImportedMessage",
    "ImportedTranscript",
    "list_opencode_sessions",
    "parse_antigravity_json",
    "parse_antigravity_jsonl",
    "parse_opencode_db",
    "parse_opencode_json",
]
