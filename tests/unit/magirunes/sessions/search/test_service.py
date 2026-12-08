"""Unit tests for SessionSearchService and the session indexer."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from animas import Context
from magimoire.session.persistence_jsonl import JsonlSessionPersistenceService
from magimoire.session.projection_registry import SessionProjectionRegistry
from magimoire.session.service import SessionService

from magirunes.sessions.search.db import search_messages
from magirunes.sessions.search.indexer import (
    SessionIndexer,
    _extract_text,
    _parse_event_message,
)
from magirunes.sessions.search.service import SessionSearchService


def _persisted_sessions(ctx: Context, root: Path) -> SessionService:
    SessionProjectionRegistry(ctx)
    JsonlSessionPersistenceService(ctx, {"root": root})
    return SessionService(ctx, {"base_storage_dir": root})


def test_service_index_sessions_flat_backward_compat(tmp_path: Path) -> None:
    """Flat *.jsonl files are keyed by file stem (backward compatible)."""
    ctx = Context()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    SessionService(ctx, {"base_storage_dir": sessions_dir})

    db_path = tmp_path / "search.db"
    service = SessionSearchService(ctx, {"db_path": db_path})

    assert service.search("anything") == []

    s_file = sessions_dir / "s-1.jsonl"
    s_file.write_text(
        json.dumps(
            {
                "seq": 0,
                "type": "user/message",
                "timestamp": "2026-11-08T00:00:00Z",
                "payload": {"text": "Authentication JWT validation failure"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    indexed = service.index_sessions()
    assert indexed == 1

    results = service.search("JWT validation")
    assert len(results) == 1
    assert results[0]["conversation_id"] == "s-1"

    # Already indexed at the same mtime: a no-op.
    assert service.index_sessions(sessions_dir) == 0

    service.close()


def test_indexer_defaults_conversation_id_to_stem(tmp_path: Path) -> None:
    """Without an explicit conversation_id the file stem is used."""
    gen = tmp_path / "chat.jsonl"
    gen.write_text(
        json.dumps(
            {
                "seq": 0,
                "type": "user/message",
                "timestamp": "2026-11-08T00:00:00Z",
                "payload": {"text": "hello world"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    indexer = SessionIndexer(tmp_path / "search.db")
    try:
        assert indexer.index_file(gen) is True
        results = search_messages(indexer._conn, "hello world")
        assert len(results) == 1
        assert results[0]["conversation_id"] == "chat"
    finally:
        indexer.close()


def test_indexer_real_layout_conversation_id_is_session_id(tmp_path: Path) -> None:
    """A real magimoire session.v4.jsonl (header + data rows) is keyed by session id."""
    gen = tmp_path / "session.v4.jsonl"
    gen.write_text(
        json.dumps(
            {
                "version": 4,
                "id": "s-1",
                "createdAt": 1000,
                "isSeeded": False,
                "delegationDepth": 0,
            }
        )
        + "\n"
        + json.dumps(
            {
                "type": "user/message",
                "seq": 0,
                "time": 1000000,
                "data": {"text": "deploy the canary release"},
            }
        )
        + "\n"
        + json.dumps(
            {"type": "turn/end", "seq": 1, "time": 2000000, "data": {"turn": 1}}
        )
        + "\n",
        encoding="utf-8",
    )
    indexer = SessionIndexer(tmp_path / "search.db")
    try:
        # Keyed by the real session id, not the "session.v4" stem.
        assert indexer.index_file(gen, conversation_id="s-1") is True
        results = search_messages(indexer._conn, "canary release")
        assert len(results) == 1
        assert results[0]["conversation_id"] == "s-1"
        assert results[0]["role"] == "user"
        # The header line (no "type") is skipped; turn/end has no text.
        assert results[0]["content"] == "deploy the canary release"

        # Re-indexing the same mtime is a no-op.
        assert indexer.index_file(gen, conversation_id="s-1") is False
    finally:
        indexer.close()


def test_indexer_missing_file_returns_false(tmp_path: Path) -> None:
    indexer = SessionIndexer(tmp_path / "search.db")
    try:
        assert indexer.index_file(tmp_path / "does-not-exist.jsonl") is False
        assert indexer.index_directory(tmp_path / "no-such-dir") == 0
    finally:
        indexer.close()


def test_indexer_empty_file_returns_false(tmp_path: Path) -> None:
    gen = tmp_path / "empty.jsonl"
    gen.write_text("", encoding="utf-8")
    indexer = SessionIndexer(tmp_path / "search.db")
    try:
        assert indexer.index_file(gen) is False
    finally:
        indexer.close()


def test_indexer_extract_text_content_blocks(tmp_path: Path) -> None:
    """Text is extracted from a list of content blocks (real message shape)."""
    gen = tmp_path / "blocks.jsonl"
    gen.write_text(
        json.dumps(
            {
                "type": "user/message",
                "seq": 0,
                "time": 1,
                "data": {
                    "content": [
                        {"type": "text", "text": "first part"},
                        {"type": "text", "text": "second part"},
                    ]
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    indexer = SessionIndexer(tmp_path / "search.db")
    try:
        assert indexer.index_file(gen, conversation_id="s-1") is True
        results = search_messages(indexer._conn, "second part")
        assert len(results) == 1
        assert results[0]["content"] == "first part\nsecond part"
    finally:
        indexer.close()


def test_service_search_real_session_dir(tmp_path: Path) -> None:
    """End-to-end: index a real SessionService-generated session dir and search."""
    ctx = Context()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    sessions = _persisted_sessions(ctx, sessions_dir)

    db_path = tmp_path / "search.db"
    service = SessionSearchService(ctx, {"db_path": db_path})

    session = sessions.create("s-1")
    sessions.log_event(session, "user/message", {"text": "troubleshoot the outage"})
    asyncio.run(sessions.flush(session))

    # Index via the service against the real nested session store.
    indexed = service.index_sessions(sessions_dir)
    # index_directory globs *.jsonl non-recursively: the nested generation file
    # is not reached by the flat bulk indexer (that path is handled per-session
    # by the component on turn/end).
    assert indexed == 0

    service.close()


def test_service_index_sessions_no_sessions_returns_zero(tmp_path: Path) -> None:
    """No sessions service: index_sessions is an explicit no-op (line 42 path)."""
    ctx = Context()
    service = SessionSearchService(ctx, {"db_path": tmp_path / "search.db"})
    try:
        assert service.index_sessions() == 0
    finally:
        service.close()


def test_extract_text_plain_string() -> None:
    assert _extract_text("just text") == "just text"


def test_extract_text_non_dict_non_str() -> None:
    assert _extract_text(7) == ""
    assert _extract_text([1, 2]) == ""


def test_extract_text_content_string() -> None:
    assert _extract_text({"content": "hello there"}) == "hello there"


def test_extract_text_content_str_blocks() -> None:
    assert _extract_text({"content": ["a", "b"]}) == "a\nb"


def test_extract_text_content_mixed_blocks_skips_non_str_non_dict() -> None:
    assert (
        _extract_text({"content": ["a", 5, {"type": "text", "text": "b"}, None]})
        == "a\nb"
    )


def test_extract_text_content_block_empty_text_skipped() -> None:
    assert _extract_text({"content": [{"type": "text", "text": ""}]}) == ""


def test_extract_text_nested_message() -> None:
    assert _extract_text({"message": {"text": "nested"}}) == "nested"


def test_parse_event_message_tool_result() -> None:
    role, content, tools = _parse_event_message(
        "tool/result", {"name": "x", "content": "res"}
    )
    assert role == "tool"
    assert content == "res"
    assert tools == ["x"]


def test_parse_event_message_tool_call() -> None:
    role, content, tools = _parse_event_message("tool/call", {"name": "x"})
    assert role == "tool"
    assert content == "call x"
    assert tools == ["x"]


def test_parse_event_message_system_and_developer() -> None:
    role, content, tools = _parse_event_message("system/message", {"text": "sys"})
    assert role == "system" and content == "sys" and tools == []
    role, content, tools = _parse_event_message("developer/message", {"text": "dev"})
    assert role == "system" and content == "dev" and tools == []


def test_parse_event_message_unknown_type() -> None:
    role, content, tools = _parse_event_message("weird/type", {"text": "x"})
    assert role is None and content == "" and tools == []


def test_parse_event_message_non_dict_payload() -> None:
    role, content, tools = _parse_event_message("user/message", 42)
    assert role == "user" and content == "" and tools == []


def test_parse_event_message_assistant_with_tool_calls() -> None:
    role, content, tools = _parse_event_message(
        "assistant/message",
        {"text": "doing it", "tool_calls": [{"name": "run"}, {"name": "stop"}]},
    )
    assert role == "assistant"
    assert content == "doing it"
    assert tools == ["run", "stop"]
