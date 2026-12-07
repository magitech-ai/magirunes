"""Component entry point registering session search service and tool."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from animas import Context
from magimoire.tools.schema import define_tool
from magimoire.tools.service import ToolService

from magirunes.sessions.search.service import SessionSearchService


def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> SessionSearchService:
    """Mounts the session search service and registers the session_search tool."""
    cfg = {**(config or {}), **kwargs}
    service = SessionSearchService(ctx, cfg)

    tools_svc: ToolService | None = getattr(ctx, "tools", None)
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

    # Auto-index on committed turn/end session event
    def _on_session_event(session: Any, event: Any) -> None:
        if getattr(event, "type", None) != "turn/end":
            return
        storage_path = getattr(session, "storage_path", None)
        if storage_path is not None:
            service.indexer.index_file(Path(storage_path))

    ctx.on("session/event", _on_session_event)
    ctx.effect(lambda: service.close)

    return service
