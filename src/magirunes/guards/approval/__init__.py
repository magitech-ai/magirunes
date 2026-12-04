"""Approval guard component package."""

from magirunes.guards.approval.component import apply
from magirunes.guards.approval.guard import ApprovalGuard
from magirunes.guards.approval.policy import ApprovalPolicy
from magirunes.guards.approval.types import (
    ApprovalDecision,
    ApprovalOutcome,
    ApprovalPresenter,
    ApprovalReasonCode,
    ApprovalScope,
    PolicyRule,
)

__all__ = [
    "ApprovalDecision",
    "ApprovalGuard",
    "ApprovalOutcome",
    "ApprovalPolicy",
    "ApprovalPresenter",
    "ApprovalReasonCode",
    "ApprovalScope",
    "PolicyRule",
    "apply",
]
