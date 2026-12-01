"""Unit tests for the opt-in Jev decision backend and its guard integration.

Consumer under test: the ``approval/request`` waterfall via
:class:`~mth_components.guards.approval.guard.ApprovalGuard`. The backend is
advisory: only a confident ``run``/``refuse`` short-circuits; everything else
escalates to the presenter, and transport failures fail closed to review.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from animas import Context
from magitech_harness.approval.service import ApprovalRequest, ApprovalService

from mth_components.guards.approval.guard import ApprovalGuard
from mth_components.guards.approval.jev import (
    REFUSE,
    REVIEW,
    RUN,
    JevDecisionBackend,
    JevVerdict,
    resolve_action,
)
from mth_components.guards.approval.policy import ApprovalPolicy
from mth_components.guards.approval.types import (
    ApprovalDecision,
    ApprovalOutcome,
    ApprovalScope,
    PolicyRule,
)


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeClient:
    """Minimal async client capturing the posted body for assertions."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.posts: list[dict[str, Any]] = []
        self.closed = False

    async def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
        self.posts.append(json)
        return _FakeResponse(self._payload)

    async def aclose(self) -> None:
        self.closed = True


def _payload(choice: str, confidence: float) -> dict[str, Any]:
    return {
        "answers": {
            "action": {
                "type": "choice",
                "choice": choice,
                "confidence": confidence,
                "probabilities": {RUN: 0.9, REVIEW: 0.05, REFUSE: 0.05},
            }
        }
    }


def _req(name: str = "bash", digest: str = "sha256:1") -> ApprovalRequest:
    return ApprovalRequest(toolName=name, arguments={"cmd": "rm -rf /"}, digest=digest)


@pytest.fixture
def ctx() -> Context:
    context = Context()
    ApprovalService(context)
    return context


# --- resolve_action: confidence floor and label routing --------------------


def test_resolve_action_high_confidence_run_and_refuse() -> None:
    assert resolve_action(JevVerdict(RUN, 0.9, {}), 0.4) == RUN
    assert resolve_action(JevVerdict(REFUSE, 0.9, {}), 0.4) == REFUSE


def test_resolve_action_low_confidence_escalates_to_review() -> None:
    assert resolve_action(JevVerdict(RUN, 0.2, {}), 0.4) == REVIEW


def test_resolve_action_unknown_label_escalates_to_review() -> None:
    assert resolve_action(JevVerdict("maybe", 0.9, {}), 0.4) == REVIEW


# --- JevDecisionBackend: request shape, parsing, client lifecycle ----------


@pytest.mark.asyncio
async def test_backend_posts_choice_and_parses_answer() -> None:
    client = _FakeClient(_payload(RUN, 0.95))
    backend = JevDecisionBackend(api_key="k", client_factory=lambda: client)

    verdict = await backend.decide(
        {"toolName": "read_file", "arguments": {"path": "a"}, "displayReason": {}}
    )

    assert verdict.action == RUN
    assert verdict.confidence == 0.95
    assert verdict.probabilities[RUN] == 0.9
    assert client.closed is True
    body = client.posts[0]
    assert body["model"] == "jev-latest"
    assert body["state"]["tool"] == "read_file"
    question = body["questions"]["action"]
    assert question["type"] == "choice"
    assert set(question["criteria"]) == {RUN, REVIEW, REFUSE}


@pytest.mark.asyncio
async def test_backend_uses_custom_endpoint_model_and_instructions() -> None:
    client = _FakeClient(_payload(REFUSE, 1.0))
    backend = JevDecisionBackend(
        api_key="k",
        model="jev-1.14.0",
        endpoint="https://example.test/v1/systemone",
        client_factory=lambda: client,
        instructions="custom",
    )
    await backend.decide({})
    assert client.posts[0]["model"] == "jev-1.14.0"
    assert client.posts[0]["questions"]["action"]["instructions"] == "custom"


@pytest.mark.asyncio
async def test_backend_default_client_factory_builds_authorized_client() -> None:
    backend = JevDecisionBackend(api_key="secret-key")
    client = backend._client_factory()  # type: ignore[attr-defined]
    assert isinstance(client, httpx.AsyncClient)
    assert client.headers["Authorization"] == "Bearer secret-key"
    await client.aclose()


@pytest.mark.asyncio
async def test_backend_closes_client_on_transport_error() -> None:
    class _BoomClient(_FakeClient):
        async def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
            raise httpx.ConnectError("down")

    client = _BoomClient({})
    backend = JevDecisionBackend(api_key="k", client_factory=lambda: client)
    with pytest.raises(httpx.ConnectError):
        await backend.decide({})
    assert client.closed is True


# --- Guard integration: backend sits between policy and presenter ----------


@pytest.mark.asyncio
async def test_guard_backend_run_skips_presenter(ctx: Context) -> None:
    presenter = AsyncMock()
    backend = AsyncMock()
    backend.decide.return_value = JevVerdict(RUN, 0.9, {})
    guard = ApprovalGuard(ctx=ctx, presenter=presenter, decision_backend=backend)
    assert await guard.evaluate_request(_req()) is True
    presenter.assert_not_awaited()


@pytest.mark.asyncio
async def test_guard_backend_refuse_denies(ctx: Context) -> None:
    presenter = AsyncMock()
    backend = AsyncMock()
    backend.decide.return_value = JevVerdict(REFUSE, 0.9, {})
    guard = ApprovalGuard(ctx=ctx, presenter=presenter, decision_backend=backend)
    assert await guard.evaluate_request(_req()) is False
    presenter.assert_not_awaited()


@pytest.mark.asyncio
async def test_guard_backend_review_falls_through_to_presenter(
    ctx: Context, tmp_path: Path
) -> None:
    backend = AsyncMock()
    backend.decide.return_value = JevVerdict(RUN, 0.1, {})  # low confidence -> review
    presenter = AsyncMock(
        return_value=ApprovalDecision(
            outcome=ApprovalOutcome.ALLOW,
            scope=ApprovalScope.ONCE,
            request_digest="sha256:1",
        )
    )
    guard = ApprovalGuard(
        ctx=ctx,
        workspace_policy_path=tmp_path / "ws.toml",
        presenter=presenter,
        decision_backend=backend,
    )
    assert await guard.evaluate_request(_req()) is True
    presenter.assert_awaited_once()


@pytest.mark.asyncio
async def test_guard_backend_failure_escalates_to_presenter(
    ctx: Context, tmp_path: Path
) -> None:
    backend = AsyncMock()
    backend.decide.side_effect = RuntimeError("jev down")
    presenter = AsyncMock(
        return_value=ApprovalDecision(
            outcome=ApprovalOutcome.DENY,
            scope=ApprovalScope.ONCE,
            request_digest="sha256:1",
        )
    )
    guard = ApprovalGuard(
        ctx=ctx,
        workspace_policy_path=tmp_path / "ws.toml",
        presenter=presenter,
        decision_backend=backend,
    )
    assert await guard.evaluate_request(_req()) is False
    presenter.assert_awaited_once()


@pytest.mark.asyncio
async def test_guard_policy_precedes_backend(ctx: Context, tmp_path: Path) -> None:
    ws = tmp_path / "ws.toml"
    ApprovalPolicy([]).save_rule(
        ws, PolicyRule(tool_pattern="bash", outcome=ApprovalOutcome.ALLOW)
    )
    backend = AsyncMock()
    guard = ApprovalGuard(ctx=ctx, workspace_policy_path=ws, decision_backend=backend)
    assert await guard.evaluate_request(_req("bash")) is True
    backend.decide.assert_not_awaited()
