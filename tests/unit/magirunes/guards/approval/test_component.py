"""Unit tests for approval guard component registration and lifecycle."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from animas import Context
from magimoire.approval.service import ApprovalRequest, ApprovalService
from magimoire.tools.schema import define_tool
from magimoire.tools.service import ToolCallData, ToolResultData, ToolService

from magirunes.guards.approval.component import apply
from magirunes.guards.approval.types import (
    ApprovalDecision,
    ApprovalOutcome,
    ApprovalScope,
)


@pytest.mark.asyncio
async def test_component_apply_and_waterfalls(tmp_path: Path) -> None:
    ctx = Context()
    ApprovalService(ctx)
    tools = ToolService(ctx)

    # Register a sample tool
    async def sample_exec(args: dict[str, str]) -> str:
        return f"Wrote {args.get('path')}"

    tools.register(
        define_tool(
            name="write_file",
            description="Write tool",
            parameters={"path": {"type": "string"}},
            execute=sample_exec,
        )
    )

    # Mount component with an interactive presenter
    presenter_mock = AsyncMock(
        return_value=ApprovalDecision(
            outcome=ApprovalOutcome.ALLOW,
            scope=ApprovalScope.SESSION,
            request_digest="sha256:digest",
        )
    )

    apply(
        ctx,
        workspace_root=tmp_path,
        presenter=presenter_mock,
        require_all_mutations=True,
    )

    # 1. Test approval/request waterfall
    req = ApprovalRequest(
        toolName="write_file", arguments={"path": "foo.txt"}, digest="sha256:digest"
    )
    verdict = await ctx.waterfall(
        "approval/request", req, default_handler=lambda r: False
    )
    assert verdict is True
    presenter_mock.assert_awaited_once()

    # 2. Test denied approval/request
    presenter_deny = AsyncMock(
        return_value=ApprovalDecision(
            outcome=ApprovalOutcome.DENY,
            scope=ApprovalScope.ONCE,
            request_digest="sha256:deny",
        )
    )
    apply(ctx, workspace_root=tmp_path, presenter=presenter_deny)
    req_deny = ApprovalRequest(toolName="bash", arguments={}, digest="sha256:deny")
    verdict_deny = await ctx.waterfall(
        "approval/request", req_deny, default_handler=lambda r: True
    )
    assert verdict_deny is False

    # 3. Tools/pre-execute waterfall through ToolService.execute
    # Denied tool execution returns ToolResultData with is_error=True
    call = ToolCallData(
        call_id="c_denied", name="write_file", arguments={"path": "denied.txt"}
    )
    result = await tools.execute(call)
    assert isinstance(result, ToolResultData)
    assert result.is_error is True
    assert "Approval denied" in result.content

    # 4. Phase 3 pipeline dict exec_view: allowed-session, deny, and safe-read
    allow_ctx = Context()
    allow_approval = ApprovalService(allow_ctx)
    apply(allow_ctx, workspace_root=tmp_path, presenter=presenter_mock)

    class _FakeSession:
        id = "s-phase3"

        def __init__(self) -> None:
            self.events: list[tuple[str, dict[str, str]]] = []

        def append(self, etype: str, payload: dict[str, str]) -> None:
            self.events.append((etype, payload))

    fake_session = _FakeSession()
    fake_agent = type("A", (), {"session": fake_session})()

    read_res = await allow_ctx.waterfall(
        "tools/pre-execute",
        {"name": "read_file", "agent": None},
        default_handler=lambda _e: {"kind": "allow"},
    )
    assert read_res == {"kind": "allow"}

    no_agent_res = await allow_ctx.waterfall(
        "tools/pre-execute",
        {"name": "write_file", "agent": None},
        default_handler=lambda _e: {"kind": "allow"},
    )
    assert no_agent_res["kind"] == "deny"

    allow_approval.set_handler(AsyncMock(return_value="allowed-session"))
    session_res = await allow_ctx.waterfall(
        "tools/pre-execute",
        {"name": "write_file", "agent": fake_agent},
        default_handler=lambda _e: {"kind": "allow"},
    )
    assert session_res == {"kind": "allow"}

    allow_approval.set_handler(AsyncMock(return_value="rejected"))
    denied_res = await allow_ctx.waterfall(
        "tools/pre-execute",
        {"name": "bash", "agent": fake_agent},
        default_handler=lambda _e: {"kind": "allow"},
    )
    assert denied_res["kind"] == "deny"
