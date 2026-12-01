"""Fail-closed layered approval guard for tool execution authorization."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from animas import Context
from magitech_harness.approval.service import ApprovalRequest
from magitech_harness.tools.service import ToolCallData

from mth_components.guards.approval.jev import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    REFUSE,
    RUN,
    DecisionBackend,
    resolve_action,
)
from mth_components.guards.approval.policy import ApprovalPolicy
from mth_components.guards.approval.types import (
    ApprovalDecision,
    ApprovalOutcome,
    ApprovalPresenter,
    ApprovalScope,
    PolicyRule,
)

logger = logging.getLogger(__name__)

# Only tools that actually exist. Phantom entries previously granted an
# invisible bypass to any future tool reusing those names (finding #20).
SAFE_READ_TOOLS = frozenset({"read_file", "lsp_definition", "lsp_references"})


class ApprovalGuard:
    """Evaluates multi-tier policies and delegates to interactive presenters."""

    def __init__(
        self,
        ctx: Context,
        workspace_policy_path: Path | None = None,
        global_policy_path: Path | None = None,
        presenter: ApprovalPresenter | None = None,
        require_all_mutations: bool = True,
        *,
        persist_project_grants: bool = False,
        decision_backend: DecisionBackend | None = None,
        confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    ) -> None:
        self.ctx = ctx
        self.workspace_policy_path = workspace_policy_path
        self.global_policy_path = global_policy_path
        self.presenter = presenter
        self.require_all_mutations = require_all_mutations
        self.persist_project_grants = persist_project_grants
        self.decision_backend = decision_backend
        self.confidence_threshold = confidence_threshold
        self.workspace_policy = (
            ApprovalPolicy.load(workspace_policy_path)
            if workspace_policy_path
            else ApprovalPolicy([])
        )
        self.global_policy = (
            ApprovalPolicy.load(global_policy_path)
            if global_policy_path
            else ApprovalPolicy([])
        )

    def set_presenter(self, presenter: ApprovalPresenter | None) -> None:
        """Sets the interactive UI presenter callback."""
        self.presenter = presenter

    async def evaluate_request(self, request: ApprovalRequest) -> bool:
        """Evaluates an ApprovalRequest against layered policies and presenter."""
        # 1. Project / Workspace policy (highest precedence)
        decision = self.workspace_policy.evaluate(request)

        # 2. Global policy fallback
        if decision is None:
            decision = self.global_policy.evaluate(request)

        if decision is not None:
            return decision.outcome is ApprovalOutcome.ALLOW

        # 3. Advisory Jev decision backend (opt-in). A confident "run" skips the
        #    human; a confident "refuse" denies; anything else falls through to
        #    the presenter. Transport failures fail closed to review, never allow.
        if self.decision_backend is not None:
            try:
                verdict = await self.decision_backend.decide(dict(request))
            except Exception:
                logger.exception(
                    "Jev decision backend failed; escalating to review"
                )
                verdict = None
            if verdict is not None:
                action = resolve_action(verdict, self.confidence_threshold)
                if action == RUN:
                    return True
                if action == REFUSE:
                    return False
                # REVIEW (and any low-confidence verdict) falls through to the
                # presenter below.

        # 4. Interactive UI presenter
        if self.presenter is not None:
            try:
                user_decision = await self.presenter(request)
            except Exception:
                logger.exception(
                    "Approval presenter raised exception; denying fail-closed"
                )
                return False

            if not isinstance(
                user_decision, ApprovalDecision
            ) or user_decision.request_digest != request.get("digest", ""):
                logger.warning(
                    "Invalid or stale approval decision; denying fail-closed"
                )
                return False

            if user_decision.outcome is ApprovalOutcome.ALLOW:
                if (
                    self.persist_project_grants
                    and user_decision.scope is ApprovalScope.PROJECT
                    and self.workspace_policy_path is not None
                ):
                    rule = PolicyRule(
                        tool_pattern=request["toolName"],
                        outcome=ApprovalOutcome.ALLOW,
                    )
                    self.workspace_policy.save_rule(self.workspace_policy_path, rule)

                return True

            return False

        # Fail-closed if no policy matches and no presenter is available
        return False

    async def handle_tool_pre_execute(
        self,
        tool_call: ToolCallData,
        next_fn: Callable[[ToolCallData], Awaitable[Any]],
    ) -> Any:
        """Pre-execute waterfall hook enforcing authorization before tool execution."""
        # If safe read tool, bypass approval if configured
        if self.require_all_mutations and tool_call.name in SAFE_READ_TOOLS:
            return await next_fn(tool_call)

        approval_svc = getattr(self.ctx, "approval", None)
        if approval_svc is not None:
            try:
                agent = getattr(tool_call, "agent", None)
            except (AttributeError, ValueError):
                agent = None
            if agent is None:
                raise PermissionError(
                    f"Approval denied for tool '{tool_call.name}': "
                    "no agent to audit against"
                )
            req = {
                "agent": agent,
                "toolName": tool_call.name,
                "displayReason": {"en": f"Invocation of tool '{tool_call.name}'"},
            }
            verdict = await approval_svc.request(req)
            if verdict != "allowed-once":
                raise PermissionError(f"Approval denied for tool '{tool_call.name}'.")

        return await next_fn(tool_call)
