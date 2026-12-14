"""Component entry point registering snapshot bridge tools and turn hooks."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from animas import Context
from magimoire.tools.schema import define_tool
from magimoire.tools.service import ToolsService

from magirunes.bridges.workspace_snapshot.service import SnapshotService


def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> SnapshotService:
    """Mounts the snapshot bridge service, tools, and session turn hook."""
    cfg = {**(config or {}), **kwargs}
    service = SnapshotService(ctx, cfg)

    async def _on_session_event(_session: Any, event: Any) -> None:
        if getattr(event, "type", None) != "turn/end":
            return
        payload = getattr(event, "payload", None)
        turn = payload.get("turn") if isinstance(payload, Mapping) else None
        turn_id = (
            f"turn_{turn}" if turn is not None else str(getattr(event, "id", "") or "")
        )
        if turn_id:
            await service.capture(turn_id)

    ctx.on("session/event", _on_session_event)

    tools_svc: ToolsService | None = getattr(ctx, "tools", None)
    if tools_svc is not None:

        async def _handle_diff(args: dict[str, Any]) -> dict[str, Any]:
            target = str(args.get("target_snapshot", "latest"))
            ws_str = args.get("workspace")
            ws = Path(str(ws_str)) if ws_str else None
            diff_text = await service.diff(target_snapshot=target, workspace=ws)
            return {
                "success": True,
                "target_snapshot": target,
                "diff": diff_text,
            }

        async def _handle_restore(args: dict[str, Any]) -> dict[str, Any]:
            cid = str(args.get("snapshot_id", "latest"))
            ws_str = args.get("workspace")
            ws = Path(str(ws_str)) if ws_str else None
            success = await service.restore(cid, workspace=ws)
            return {
                "success": success,
                "snapshot_id": cid,
            }

        tools_svc.register(
            define_tool(
                name="snapshot_diff",
                description="Show unified diff between snapshot and current workspace.",
                parameters={
                    "target_snapshot": {
                        "type": "string",
                        "description": "Snapshot ID or 'latest' (default).",
                    },
                    "workspace": {
                        "type": "string",
                        "description": "Optional workspace root path override.",
                    },
                },
                output={
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "success": {"type": "boolean"},
                            "target_snapshot": {"type": "string"},
                            "diff": {"type": "string"},
                        },
                    },
                    "render": lambda _args, value: [
                        {
                            "type": "text",
                            "text": str(value.get("diff", ""))
                            if isinstance(value, Mapping)
                            else str(value),
                        }
                    ],
                },
                execute=_handle_diff,
            )
        )

        tools_svc.register(
            define_tool(
                name="snapshot_restore",
                description="Restore workspace files to a specific snapshot state.",
                parameters={
                    "snapshot_id": {
                        "type": "string",
                        "description": "Snapshot ID or 'latest' to restore.",
                        "required": True,
                    },
                    "workspace": {
                        "type": "string",
                        "description": "Optional workspace root path override.",
                    },
                },
                output={
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "success": {"type": "boolean"},
                            "snapshot_id": {"type": "string"},
                        },
                    },
                    "render": lambda _args, value: [
                        {
                            "type": "text",
                            "text": f"Restored snapshot {value.get('snapshot_id', '')}"
                            if isinstance(value, Mapping)
                            else str(value),
                        }
                    ],
                },
                execute=_handle_restore,
            )
        )

    return service
