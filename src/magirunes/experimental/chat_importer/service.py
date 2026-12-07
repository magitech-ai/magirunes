"""Animas service and ``chat_import`` tool for OpenCode & Antigravity imports."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, ClassVar

from animas import Context, Service
from magimoire.session.store import Session
from magimoire.tools.schema import ToolArgsError, define_tool

from .parsers import (
    ImportedTranscript,
    list_opencode_sessions,
    parse_antigravity_json,
    parse_antigravity_jsonl,
    parse_opencode_db,
    parse_opencode_json,
)


def materialize_transcript(
    session: Session, transcript: ImportedTranscript
) -> dict[str, Any]:
    """Append normalized *transcript* messages as valid v4 events onto *session*."""
    turn = 0
    step = 0
    turn_open = False
    user_seqs: list[int] = []
    imported_count = 0

    for idx, msg in enumerate(transcript.messages):
        msg_id = msg.message_id or f"imp-{transcript.source}-{idx}"
        if msg.role == "user":
            if turn_open:
                session.append(
                    "turn/end", {"turn": turn, "reason": {"kind": "completed"}}
                )
            turn += 1
            step = 0
            turn_open = True
            session.append("turn/start", {"turn": turn})
            ev = session.append(
                "user/message",
                {
                    "role": "user",
                    "id": msg_id,
                    "content": [{"type": "text", "text": msg.text}],
                    "source": {"kind": "user"},
                },
                surface_op="append",
            )
            user_seqs.append(ev.seq)
            imported_count += 1
        else:
            if not turn_open:
                turn += 1
                step = 0
                turn_open = True
                session.append("turn/start", {"turn": turn})
            step += 1
            session.append(
                "assistant/message",
                {
                    "turn": turn,
                    "step": step,
                    "stream": [],
                    "message": {
                        "id": msg_id,
                        "role": "assistant",
                        "content": [{"type": "text", "text": msg.text}],
                        "source": {
                            "kind": "model",
                            "provider": msg.provider,
                            "model": msg.model,
                        },
                    },
                },
                surface_op="append",
            )
            imported_count += 1

    if turn_open:
        session.append("turn/end", {"turn": turn, "reason": {"kind": "completed"}})

    if transcript.title:
        session.append(
            "session/title",
            {
                "title": transcript.title,
                "messageSeqs": user_seqs,
                "source": {"kind": "user"},
            },
        )

    return {
        "session_id": session.session_id,
        "source": transcript.source,
        "external_id": transcript.external_id,
        "title": transcript.title,
        "turns": turn,
        "messages_imported": imported_count,
        "event_count": len(session.events),
    }


class ChatImporterService(Service):
    """``ctx.chatImporter``: Import OpenCode & Antigravity sessions into Magimoire."""

    provide = "chatImporter"
    inject: ClassVar[list[str]] = []

    def __init__(
        self,
        ctx: Context,
        config: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(ctx, "chatImporter")
        self._config = dict(config or {})

    async def init(self) -> Callable[[], None]:
        """Register the optional ``chat_import`` tool when ``ctx.tools`` is mounted."""
        disposer = self._register_tool()

        def dispose() -> None:
            if disposer is not None:
                disposer()

        return dispose

    def list_opencode(self, db_path: str | Path) -> list[dict[str, Any]]:
        """List available sessions in an OpenCode SQLite DB."""
        return list_opencode_sessions(db_path)

    async def import_opencode(
        self,
        path: str | Path,
        *,
        session_id: str | None = None,
        target_session_id: str | None = None,
    ) -> dict[str, Any]:
        """Import one OpenCode session from ``opencode.db`` or an export ``.json``."""
        file_path = Path(path).expanduser().resolve()
        if file_path.suffix.lower() == ".json":
            transcript = parse_opencode_json(file_path)
        else:
            transcript = parse_opencode_db(file_path, session_id=session_id)
        return await self._persist_transcript(
            transcript, target_session_id=target_session_id
        )

    async def import_antigravity(
        self,
        path: str | Path,
        *,
        session_id: str | None = None,
        title: str | None = None,
        target_session_id: str | None = None,
    ) -> dict[str, Any]:
        """Import an Antigravity ``transcript.jsonl`` or JSON export."""
        file_path = Path(path).expanduser().resolve()
        if file_path.suffix.lower() == ".jsonl":
            transcript = parse_antigravity_jsonl(
                file_path, session_id=session_id, title=title
            )
        else:
            transcript = parse_antigravity_json(file_path)
        return await self._persist_transcript(
            transcript, target_session_id=target_session_id
        )

    async def _persist_transcript(
        self,
        transcript: ImportedTranscript,
        *,
        target_session_id: str | None = None,
    ) -> dict[str, Any]:
        sid = target_session_id or f"import-{transcript.source}-{uuid.uuid4().hex[:10]}"
        meta: dict[str, Any] = {
            "importedFrom": transcript.source,
            "externalId": transcript.external_id,
        }
        if transcript.directory:
            meta["directory"] = transcript.directory

        agent_loop = self.ctx.get("agentLoop", None, strict=False)
        if agent_loop is not None:
            agent = await agent_loop.create(sid, meta=meta)
            session = agent.session
        else:
            session = Session.create(sid)

        summary = materialize_transcript(session, transcript)
        sessions_svc = self.ctx.get("sessions", None, strict=False)
        if agent_loop is not None and sessions_svc is not None:
            await sessions_svc.flush(session)
        return summary

    def _register_tool(self) -> Callable[[], None] | None:
        tools = self.ctx.get("tools", None, strict=False)
        if tools is None:
            return None

        async def _execute(
            args: dict[str, Any], _exec_view: dict[str, Any] | None = None
        ) -> dict[str, Any]:
            action = str(args["action"])
            raw_path = str(args.get("path", "")).strip()
            if not raw_path:
                raise ToolArgsError(["path must be a non-empty file path"])
            if action == "list_opencode":
                return {"sessions": self.list_opencode(raw_path)}
            if action == "import_opencode":
                return await self.import_opencode(
                    raw_path,
                    session_id=args.get("session_id"),
                    target_session_id=args.get("target_session_id"),
                )
            return await self.import_antigravity(
                raw_path,
                session_id=args.get("session_id"),
                title=args.get("title"),
                target_session_id=args.get("target_session_id"),
            )

        tool = define_tool(
            name="chat_import",
            description=(
                "List or import OpenCode and Antigravity chat transcripts into "
                "Magimoire session storage."
            ),
            parameters={
                "action": {
                    "type": "string",
                    "required": True,
                    "enum": ["list_opencode", "import_opencode", "import_antigravity"],
                },
                "path": {
                    "type": "string",
                    "required": True,
                    "description": (
                        "Path to opencode.db, export .json, or transcript.jsonl."
                    ),
                },
                "session_id": {
                    "type": "string",
                    "description": (
                        "Optional source session ID (for opencode.db or JSONL)."
                    ),
                },
                "title": {
                    "type": "string",
                    "description": "Optional session title override for JSONL imports.",
                },
                "target_session_id": {
                    "type": "string",
                    "description": "Optional Magimoire destination session ID.",
                },
            },
            output={
                "schema": {"type": "object", "additionalProperties": True},
                "render": lambda _args, value: [
                    {"type": "text", "text": json.dumps(value, default=str)}
                ],
            },
            execute=_execute,
        )
        return tools.register(tool)  # type: ignore[no-any-return]


def apply(
    ctx: Context,
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount ``ctx.chatImporter`` on *ctx*."""
    cfg = {**(config or {}), **kwargs}
    ctx.use(ChatImporterService, cfg)


apply.inject = []  # type: ignore[attr-defined]

__all__ = ["ChatImporterService", "apply", "materialize_transcript"]
