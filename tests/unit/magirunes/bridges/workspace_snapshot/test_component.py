"""Unit tests for snapshot bridge component tools and turn waterfall."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from animas import Context
from magimoire.tools.service import ToolsService

from magirunes.bridges.workspace_snapshot.component import apply


@pytest.mark.asyncio
async def test_snapshot_component_session_event_and_tools(tmp_path: Path) -> None:
    ctx = Context()
    tools = ToolsService(ctx)

    service = apply(
        ctx,
        snapshots_root=tmp_path / "snapshots",
        workspace_root=tmp_path / "ws",
    )
    assert service is not None

    # 1. Canonical session/event turn/end captures turn snapshot
    with patch.object(
        service, "capture", AsyncMock(return_value="sha_turn_1")
    ) as mock_cap:
        ctx.emit(
            "session/event",
            SimpleNamespace(id="s1"),
            SimpleNamespace(id="ev1", type="turn/end", payload={"turn": 101}),
        )
        await asyncio.sleep(0)
        mock_cap.assert_awaited_once_with("turn_101")

    # Non-turn/end or empty turn id skips capture
    with patch.object(service, "capture", AsyncMock()) as mock_cap_empty:
        ctx.emit(
            "session/event",
            SimpleNamespace(id="s1"),
            SimpleNamespace(id="ev0", type="user/message", payload={}),
        )
        ctx.emit(
            "session/event",
            SimpleNamespace(id="s1"),
            SimpleNamespace(id="", type="turn/end", payload="invalid"),
        )
        await asyncio.sleep(0)
        mock_cap_empty.assert_not_awaited()

    # 2. Tool snapshot_diff + output render
    diff_tool = tools.get("snapshot_diff")
    assert diff_tool is not None
    with patch.object(service, "diff", AsyncMock(return_value="diff output")):
        res_diff = await diff_tool["execute"](
            {"target_snapshot": "t1", "workspace": str(tmp_path / "custom_ws")}
        )
        assert res_diff["success"] is True
        assert res_diff["diff"] == "diff output"
        rendered = diff_tool["output"]["render"]({}, res_diff)
        assert rendered == [{"type": "text", "text": "diff output"}]
        assert diff_tool["output"]["render"]({}, "raw") == [
            {"type": "text", "text": "raw"}
        ]

    # 3. Tool snapshot_restore + output render
    restore_tool = tools.get("snapshot_restore")
    assert restore_tool is not None
    with patch.object(service, "restore", AsyncMock(return_value=True)):
        res_restore = await restore_tool["execute"](
            {"snapshot_id": "t1", "workspace": str(tmp_path / "custom_ws")}
        )
        assert res_restore["success"] is True
        assert res_restore["snapshot_id"] == "t1"
        rendered_r = restore_tool["output"]["render"]({}, res_restore)
        assert "t1" in rendered_r[0]["text"]
        assert restore_tool["output"]["render"]({}, "raw") == [
            {"type": "text", "text": "raw"}
        ]

    # 4. Context without tools
    empty_ctx = Context()
    s2 = apply(empty_ctx)
    assert s2 is not None
