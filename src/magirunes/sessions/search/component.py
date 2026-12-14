"""Component entry point registering session search service and tool."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from animas import Context
from magimoire.session.persistence_jsonl import (
    find_session_dir,
    resolve_current_generation,
)
from magimoire.tools.schema import define_tool
from magimoire.tools.service import ToolsService

from magirunes.sessions.search.service import SessionSearchService

logger = logging.getLogger(__name__)


def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> SessionSearchService:
    """Mounts the session search service and registers the session_search tool."""
    cfg = {**(config or {}), **kwargs}
    service = SessionSearchService(ctx, cfg)

    tools_svc: ToolsService | None = getattr(ctx, "tools", None)
    if tools_svc is not None:

        async def _handle_search(args: dict[str, Any]) -> dict[str, Any]:
            query = str(args.get("query", ""))
            limit = int(args.get("limit", 10))
            matches = service.search(query, limit=limit)
            return {
                "success": True,
                "query": query,
                "count": len(matches),
                "matches": matches,
            }

        tools_svc.register(
            define_tool(
                name="session_search",
                description=(
                    "Search historical conversations, messages, "
                    "and tool invocations via FTS5."
                ),
                parameters={
                    "query": {
                        "type": "string",
                        "description": "Search query terms.",
                        "required": True,
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of results to return.",
                    },
                },
                output={
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "success": {"type": "boolean"},
                            "query": {"type": "string"},
                            "count": {"type": "integer"},
                            "matches": {
                                "type": "array",
                                "items": {"type": "json"},
                            },
                        },
                    },
                    "render": lambda _args, value: [
                        {
                            "type": "text",
                            "text": f"{value.get('count', 0)} match(es)"
                            if isinstance(value, Mapping)
                            else str(value),
                        }
                    ],
                },
                execute=_handle_search,
            )
        )

    # Auto-index on committed turn/end session event.
    #
    # A magimoire Session has no ``storage_path`` attribute, so the previous
    # ``getattr(session, "storage_path", None)`` always returned None and the
    # turn/end re-index silently never fired (magitech-ai/magirunes#143).
    # Real sessions live under
    # ``<base_storage_dir>/<project>/<encoded-session-id>/session.vN.jsonl``.
    # On turn/end we resolve the session directory via magimoire's
    # find_session_dir and index the current generation file, keyed by the
    # real session id (not the ``session.vN`` file stem).
    #
    # Missing base_storage_dir / session id / directory / generation is an
    # explicit logged skip: a single misconfigured or not-yet-persisted session
    # must never crash the session/event bus. This is a skip, not a silent
    # swallow — each case is logged at WARNING.
    def _on_session_event(session: Any, event: Any) -> None:
        if getattr(event, "type", None) != "turn/end":
            return

        sessions_svc = getattr(ctx, "sessions", None)
        base_storage_dir = (
            getattr(sessions_svc, "base_storage_dir", None)
            if sessions_svc is not None
            else None
        )
        if base_storage_dir is None:
            logger.warning(
                "session_search: skipping turn/end FTS indexing; "
                "sessions base_storage_dir is not configured"
            )
            return

        session_id = getattr(session, "session_id", None)
        if session_id is None:
            logger.warning(
                "session_search: skipping turn/end FTS indexing; "
                "session has no session_id"
            )
            return

        session_id_str = str(session_id)
        session_dir = find_session_dir(Path(base_storage_dir), session_id_str)
        if session_dir is None:
            logger.warning(
                "session_search: skipping turn/end FTS indexing; "
                "no session directory for session %s",
                session_id_str,
            )
            return

        try:
            resolved = resolve_current_generation(session_dir)
        except Exception as exc:
            logger.warning(
                "session_search: skipping turn/end FTS indexing; "
                "cannot resolve generation for session %s: %s",
                session_id_str,
                exc,
            )
            return
        if resolved is None:
            logger.warning(
                "session_search: skipping turn/end FTS indexing; "
                "no generation file for session %s",
                session_id_str,
            )
            return

        _version, gen_path = resolved
        service.indexer.index_file(gen_path, conversation_id=session_id_str)

    ctx.on("session/event", _on_session_event)
    ctx.effect(lambda: service.close)

    return service
