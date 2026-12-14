"""Unit tests for session search component and tool execution."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from animas import Context
from magimoire.session.events import EventType, SessionEvent
from magimoire.session.persistence_jsonl import (
    JsonlSessionPersistenceService,
    session_dir,
)
from magimoire.session.projection_registry import SessionProjectionRegistry
from magimoire.session.service import SessionService
from magimoire.tools.service import ToolsService

from magirunes.sessions.search.component import apply


def _turn_end(session_id: str = "s-1", seq: int = 2) -> SessionEvent:
    return SessionEvent(
        id=f"{session_id}:{seq}",
        session_id=session_id,
        type="turn/end",
        timestamp=1000.0,
        payload={"turn": 1, "reason": {"kind": "done"}},
        seq=seq,
    )


def _persisted_sessions(ctx: Context, root: Path) -> SessionService:
    """Build a ctx.sessions backed by a real JSONL persistence root."""
    SessionProjectionRegistry(ctx)
    JsonlSessionPersistenceService(ctx, {"root": root})
    return SessionService(ctx, {"base_storage_dir": root})


@pytest.mark.asyncio
async def test_component_mounts_service_and_tool(tmp_path: Path) -> None:
    ctx = Context()
    ToolsService(ctx)
    service = apply(ctx, db_path=tmp_path / "search.db")
    assert service is not None
    assert ctx.tools.get("session_search") is not None
    service.close()


@pytest.mark.asyncio
async def test_turn_end_indexes_real_session(tmp_path: Path) -> None:
    """Real turn/end indexes a real nested session dir and is FTS-searchable."""
    ctx = Context()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    sessions = _persisted_sessions(ctx, sessions_dir)
    tools = ToolsService(ctx)
    service = apply(ctx, db_path=tmp_path / "search.db")

    session = sessions.create("s-1")
    sessions.log_event(
        session,
        EventType.USER_MESSAGE,
        {"text": "How do I configure nginx reverse proxy?"},
    )
    await sessions.flush(session)

    turn_end = _turn_end()
    ctx.emit("session/event", session, turn_end)

    tool = tools.get("session_search")
    assert tool is not None
    res = await tool["execute"]({"query": "nginx reverse proxy", "limit": 5})
    assert res["success"] is True
    assert res["count"] == 1
    assert res["matches"][0]["conversation_id"] == "s-1"
    # Keyed by the real session id, not the "session.v4" file stem.
    assert res["matches"][0]["conversation_id"] != "session.v4"

    service.close()


@pytest.mark.asyncio
async def test_turn_end_skips_when_no_sessions_service(tmp_path: Path) -> None:
    ctx = Context()  # no sessions service mounted
    service = apply(ctx, db_path=tmp_path / "search.db")
    session = SimpleNamespace(session_id="s-1")
    ctx.emit("session/event", session, _turn_end())
    assert service.search("anything") == []
    service.close()


@pytest.mark.asyncio
async def test_turn_end_skips_when_no_base_storage_dir(tmp_path: Path) -> None:
    ctx = Context()
    SessionService(ctx)  # memory-only: no base_storage_dir
    service = apply(ctx, db_path=tmp_path / "search.db")
    session = SimpleNamespace(session_id="s-1")
    ctx.emit("session/event", session, _turn_end())
    assert service.search("anything") == []
    service.close()


@pytest.mark.asyncio
async def test_turn_end_skips_when_session_has_no_id(tmp_path: Path) -> None:
    ctx = Context()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    _persisted_sessions(ctx, sessions_dir)
    service = apply(ctx, db_path=tmp_path / "search.db")
    session = SimpleNamespace(session_id=None)  # no session_id
    ctx.emit("session/event", session, _turn_end())
    assert service.search("anything") == []
    service.close()


@pytest.mark.asyncio
async def test_turn_end_skips_when_no_session_directory(tmp_path: Path) -> None:
    """Session created but never written: no directory on disk yet."""
    ctx = Context()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    sessions = _persisted_sessions(ctx, sessions_dir)
    service = apply(ctx, db_path=tmp_path / "search.db")
    # Created but unmaterialized: no directory on disk yet.
    sessions.create("pending-id")
    ctx.emit(
        "session/event",
        SimpleNamespace(session_id="pending-id"),
        _turn_end(session_id="pending-id"),
    )
    assert service.search("anything") == []
    service.close()


@pytest.mark.asyncio
async def test_turn_end_skips_when_no_generation_file(tmp_path: Path) -> None:
    """Session directory exists but holds no committed generation file."""
    ctx = Context()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    _persisted_sessions(ctx, sessions_dir)
    service = apply(ctx, db_path=tmp_path / "search.db")
    # An empty session directory (no generation file) is not indexable.
    session_dir(sessions_dir, None, "empty-id").mkdir(parents=True)
    ctx.emit(
        "session/event",
        SimpleNamespace(session_id="empty-id"),
        _turn_end(session_id="empty-id"),
    )
    assert service.search("anything") == []
    service.close()


@pytest.mark.asyncio
async def test_turn_end_skips_when_generation_artifact_is_compressed(
    tmp_path: Path, caplog
) -> None:
    """A .jsonl.zstd artifact in the session dir must not crash the event bus.

    resolve_current_generation raises SessionPersistenceCorruptionError when a
    compressed artifact is present; the handler must catch it, log a WARNING,
    and skip indexing rather than propagate out of session/event.
    """
    ctx = Context()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    _persisted_sessions(ctx, sessions_dir)
    service = apply(ctx, db_path=tmp_path / "search.db")

    # A compressed artifact is not a committed generation and is unreadable.
    session_dir(sessions_dir, None, "corrupt-id").mkdir(parents=True)
    (
        session_dir(sessions_dir, None, "corrupt-id") / "session.v4.jsonl.zstd"
    ).write_bytes(b"fake compressed garbage\n")

    with caplog.at_level("WARNING"):
        ctx.emit(
            "session/event",
            SimpleNamespace(session_id="corrupt-id"),
            _turn_end(session_id="corrupt-id"),
        )

    # Handler did not raise; nothing indexed.
    assert service.search("anything") == []
    assert any(
        "cannot resolve generation for session corrupt-id" in record.getMessage()
        for record in caplog.records
    ), caplog.text
    service.close()


@pytest.mark.asyncio
async def test_non_turn_end_event_does_not_index(tmp_path: Path) -> None:
    """Indexing only fires on turn/end; a flushed user/message alone is not indexed."""
    ctx = Context()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    sessions = _persisted_sessions(ctx, sessions_dir)
    service = apply(ctx, db_path=tmp_path / "search.db")

    session = sessions.create("s-1")
    sessions.log_event(
        session,
        EventType.USER_MESSAGE,
        {"text": "should not be indexed yet"},
    )
    await sessions.flush(session)

    assert service.search("should not be indexed yet") == []
    service.close()
