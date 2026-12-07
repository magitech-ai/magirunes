"""Standalone GitHub webhook intake bundle for Magimoire sessions and goals."""

from __future__ import annotations

from .component import apply
from .service import DEFAULT_EVENTS, WebhookGithubService

__all__ = ["DEFAULT_EVENTS", "WebhookGithubService", "apply"]
