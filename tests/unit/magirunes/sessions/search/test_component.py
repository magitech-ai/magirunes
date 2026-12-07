"""Unit tests for session search component and tool execution."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from animas import Context
from magimoire.tools.service import ToolService

from magirunes.sessions.search.component import apply


@pytest.mark.asyncio
async def test_session_search_component_and_tool(tmp_path: Path) -> None:
    ctx = Context()
    tools = ToolService(ctx)

    db_path = tmp_path / "search.db"
    service = apply(ctx, db_path=db_path)
    assert service is not None

    tool = tools.get("session_search")
    assert tool is not None

    # Write a test log
    log_file = tmp_path / "chat.jsonl"
    log_file.write_text(
        json.dumps(
            {
                "seq": 1,
                "type": "user/message",
                "timestamp": "2026-11-08T00:00:00Z",
                "payload": {"text": "How do I configure nginx reverse proxy?"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # Trigger canonical session/event turn/end
    mock_session = SimpleNamespace(storage_path=log_file)
    ctx.emit("session/event", mock_session, SimpleNamespace(type="user/message"))
    ctx.emit("session/event", mock_session, SimpleNamespace(type="turn/end"))

    # Turn/end with no storage_path
    ctx.emit(
        "session/event",
        SimpleNamespace(storage_path=None),
        SimpleNamespace(type="turn/end"),
    )

    # Execute session_search tool + output render
    res = await tool["execute"]({"query": "nginx reverse proxy", "limit": 5})
    assert res["success"] is True
    assert res["count"] == 1
    assert res["matches"][0]["conversation_id"] == "chat"
    assert tool["output"]["render"]({}, res) == [
        {"type": "text", "text": "1 match(es)"}
    ]
    assert tool["output"]["render"]({}, "raw") == [{"type": "text", "text": "raw"}]

    # Context without tools
    empty_ctx = Context()
    svc2 = apply(empty_ctx, db_path=tmp_path / "search2.db")
    assert svc2 is not None

    service.close()
    svc2.close()
