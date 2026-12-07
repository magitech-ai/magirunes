"""Unit and persistence roundtrip tests for ``experimental/chat_importer``."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from animas import Context
from magimoire import create_harness
from magimoire.session.store import Session
from magimoire.tools.schema import ToolArgsError

from magirunes.experimental.chat_importer import (
    ChatImporterService,
    ImportedMessage,
    ImportedTranscript,
    apply,
    list_opencode_sessions,
    parse_antigravity_json,
    parse_antigravity_jsonl,
    parse_opencode_db,
    parse_opencode_json,
)
from magirunes.experimental.chat_importer.parsers import _extract_step_text
from magirunes.experimental.chat_importer.service import materialize_transcript


def _create_opencode_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE session (
            id TEXT PRIMARY KEY,
            title TEXT,
            directory TEXT,
            time_created INTEGER,
            time_updated INTEGER
        );
        CREATE TABLE message (
            id TEXT PRIMARY KEY,
            session_id TEXT,
            time_created INTEGER,
            data TEXT
        );
        CREATE TABLE part (
            id TEXT PRIMARY KEY,
            message_id TEXT,
            session_id TEXT,
            time_created INTEGER,
            data TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO session VALUES (?, ?, ?, ?, ?)",
        ("ses_1", "Debug Auth", "/repo/app", 1000, 2000),
    )
    conn.execute(
        "INSERT INTO session VALUES (?, ?, ?, ?, ?)",
        ("ses_2", None, None, 500, 900),
    )
    conn.executemany(
        "INSERT INTO message VALUES (?, ?, ?, ?)",
        [
            (
                "m1",
                "ses_1",
                1001,
                json.dumps(
                    {
                        "role": "user",
                        "model": {"providerID": "openrouter", "modelID": "hy4"},
                    }
                ),
            ),
            (
                "m2",
                "ses_1",
                1002,
                json.dumps(
                    {
                        "role": "assistant",
                        "providerID": "openrouter",
                        "modelID": "hy4",
                    }
                ),
            ),
            ("m3", "ses_1", 1003, json.dumps({"role": "system"})),
            ("m4", "ses_1", 1004, json.dumps(["not-a-dict"])),
            ("m5", "ses_1", 1005, json.dumps({"role": "user"})),
        ],
    )
    conn.executemany(
        "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
        [
            (
                "p1",
                "m1",
                "ses_1",
                1001,
                json.dumps({"type": "text", "text": "Fix login"}),
            ),
            (
                "p2",
                "m2",
                "ses_1",
                1002,
                json.dumps({"type": "reasoning", "text": "..."}),
            ),
            ("p3", "m2", "ses_1", 1003, json.dumps({"type": "text", "text": "Done!"})),
            ("p4", "m2", "ses_1", 1004, json.dumps(["ignored"])),
            ("p5", "m5", "ses_1", 1005, json.dumps({"type": "text", "text": "   "})),
        ],
    )
    conn.commit()
    conn.close()


@pytest.mark.asyncio
async def test_import_opencode_db_and_json_persists_valid_v4_session(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "opencode.db"
    _create_opencode_db(db_path)

    sessions = list_opencode_sessions(db_path)
    assert [s["id"] for s in sessions] == ["ses_1", "ses_2"]
    assert sessions[0]["title"] == "Debug Auth"

    # Latest session default + explicit session_id + missing errors
    latest = parse_opencode_db(db_path)
    assert latest.external_id == "ses_1"
    assert len(latest.messages) == 2
    assert latest.messages[0].role == "user"
    assert latest.messages[1].text == "Done!"
    assert parse_opencode_db(db_path, session_id="ses_2").messages == []

    with pytest.raises(ValueError, match="not found"):
        parse_opencode_db(db_path, session_id="does-not-exist")
    with pytest.raises(FileNotFoundError):
        parse_opencode_db(tmp_path / "missing.db")

    # OpenCode JSON export
    export_json = tmp_path / "oc_export.json"
    export_json.write_text(
        json.dumps(
            {
                "info": {"id": "ses_json", "title": "Exported", "directory": "/tmp/x"},
                "messages": [
                    "skip-non-mapping",
                    {
                        "info": {"id": "jm1", "role": "user"},
                        "parts": [{"type": "text", "text": "Hello OC"}],
                    },
                    {
                        "info": {"role": "system"},
                        "parts": [{"type": "text", "text": "skip"}],
                    },
                    {
                        "info": {"role": "assistant"},
                        "parts": [{"type": "text", "text": "   "}],
                    },
                    {
                        "info": {
                            "id": "jm2",
                            "role": "assistant",
                            "providerID": "nvidia",
                            "modelID": "nemotron",
                        },
                        "parts": [{"type": "text", "text": "Hi from OC"}, "skip"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    parsed_json = parse_opencode_json(export_json)
    assert parsed_json.external_id == "ses_json"
    assert len(parsed_json.messages) == 2

    bad_oc = tmp_path / "bad_oc.json"
    bad_oc.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be an object"):
        parse_opencode_json(bad_oc)

    # Full Magimoire harness persistence roundtrip!
    ctx = create_harness(storage_dir=str(tmp_path / "harness"))
    await ctx.flush()
    apply(ctx)
    await ctx.flush()
    importer: ChatImporterService = ctx.chatImporter

    res_db = await importer.import_opencode(
        db_path, session_id="ses_1", target_session_id="imp-oc-db"
    )
    assert res_db["session_id"] == "imp-oc-db"
    assert res_db["messages_imported"] == 2
    assert res_db["turns"] == 1

    res_json = await importer.import_opencode(
        export_json, target_session_id="imp-oc-json"
    )
    assert res_json["messages_imported"] == 2

    # Reload persisted v4 session from disk and verify events & user-pinned title
    loaded = ctx.sessions.load("imp-oc-db")
    event_types = [ev.type for ev in loaded.events]
    assert "user/message" in event_types
    assert "assistant/message" in event_types
    titles = [ev.payload for ev in loaded.events if ev.type == "session/title"]
    assert any(
        t["title"] == "Debug Auth" and t["source"] == {"kind": "user"} for t in titles
    )
    folded_title = ctx.sessionTitle.get(loaded)
    assert folded_title is not None
    assert folded_title["title"] == "Debug Auth"
    assert folded_title["source"] == {"kind": "user"}
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_import_antigravity_jsonl_json_and_tool(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "transcript.jsonl"
    jsonl_path.write_text(
        "\n".join(
            [
                "",
                json.dumps(["ignored-non-object"]),
                json.dumps(
                    {
                        "step_index": 0,
                        "source": "USER_EXPLICIT",
                        "type": "USER_INPUT",
                        "content": "Build P2-5",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-neon",
                        "content": [{"type": "text", "text": "Implemented!"}],
                    }
                ),
                json.dumps(
                    {
                        "step_index": 2,
                        "source": "MODEL",
                        "type": "GENERIC",
                        "content": "tool noise",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 3,
                        "source": "USER_EXPLICIT",
                        "type": "USER_INPUT",
                        "content": "   ",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 4,
                        "source": "USER_EXPLICIT",
                        "type": "USER_INPUT",
                        "content": "Second turn",
                    }
                ),
            ]
        ),
        encoding="utf-8",
    )

    parsed_jsonl = parse_antigravity_jsonl(
        jsonl_path, session_id="ag-1", title="AG Session"
    )
    assert parsed_jsonl.external_id == "ag-1"
    assert len(parsed_jsonl.messages) == 3

    ag_json = tmp_path / "ag_export.json"
    ag_json.write_text(
        json.dumps(
            {
                "conversation_id": "conv-42",
                "title": "AG Export",
                "workspace": "/work",
                "messages": [
                    "skip",
                    {"role": "assistant", "content": "Leading assistant message"},
                    {"role": "user", "content": "Follow-up"},
                    {"role": "system", "content": "ignored"},
                ],
            }
        ),
        encoding="utf-8",
    )
    parsed_ag = parse_antigravity_json(ag_json)
    assert parsed_ag.external_id == "conv-42"
    assert len(parsed_ag.messages) == 2

    bad_ag = tmp_path / "bad_ag.json"
    bad_ag.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be an object"):
        parse_antigravity_json(bad_ag)

    assert _extract_step_text(123) == ""

    # Test model-facing chat_import tool
    db_path = tmp_path / "oc2.db"
    _create_opencode_db(db_path)

    ctx = create_harness(storage_dir=str(tmp_path / "harness2"))
    await ctx.flush()
    apply(ctx)
    await ctx.flush()

    tool = ctx.tools.get("chat_import")
    assert tool is not None

    with pytest.raises(ToolArgsError, match="non-empty file path"):
        await tool["execute"]({"action": "list_opencode", "path": "   "}, None)

    listed = await tool["execute"](
        {"action": "list_opencode", "path": str(db_path)}, None
    )
    assert len(listed["sessions"]) == 2
    assert (
        tool["output"]["render"]({"action": "list_opencode"}, listed)[0]["type"]
        == "text"
    )

    imp_oc = await tool["execute"](
        {"action": "import_opencode", "path": str(db_path), "session_id": "ses_1"},
        None,
    )
    assert imp_oc["messages_imported"] == 2

    imp_ag1 = await tool["execute"](
        {
            "action": "import_antigravity",
            "path": str(jsonl_path),
            "title": "From JSONL",
            "target_session_id": "ag-jsonl-target",
        },
        None,
    )
    assert imp_ag1["turns"] == 2
    assert imp_ag1["messages_imported"] == 3

    imp_ag2 = await tool["execute"](
        {"action": "import_antigravity", "path": str(ag_json)}, None
    )
    assert imp_ag2["messages_imported"] == 2
    await ctx.fiber.dispose()


@pytest.mark.asyncio
async def test_chat_importer_bare_context_and_empty_transcript(tmp_path: Path) -> None:
    bare = Context()
    apply(bare)
    await bare.flush()
    svc: ChatImporterService = bare.chatImporter

    empty = ImportedTranscript(source="antigravity", external_id="empty-1")
    sess = Session.create("empty-target")
    summary = materialize_transcript(sess, empty)
    assert summary["turns"] == 0
    assert summary["messages_imported"] == 0

    # Leading assistant message without prior user message opens turn 1 cleanly
    lead = ImportedTranscript(
        source="opencode",
        external_id="lead-1",
        messages=[ImportedMessage(role="assistant", text="Opening note")],
    )
    res = await svc._persist_transcript(lead)
    assert res["turns"] == 1
    assert res["messages_imported"] == 1
    await bare.fiber.dispose()
