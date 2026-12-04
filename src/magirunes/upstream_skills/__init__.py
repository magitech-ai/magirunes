"""Verified upstream skills downloads."""

from __future__ import annotations

from magirunes.upstream_skills.service import UpstreamSkillsService, apply
from magirunes.upstream_skills.types import UpstreamSkillSet, UpstreamSkillsHandle

__all__ = ["UpstreamSkillSet", "UpstreamSkillsHandle", "UpstreamSkillsService", "apply"]
