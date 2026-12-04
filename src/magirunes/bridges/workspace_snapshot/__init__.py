"""Snapshot bridge component package."""

from magirunes.bridges.workspace_snapshot.component import apply
from magirunes.bridges.workspace_snapshot.git import SnapshotEngine
from magirunes.bridges.workspace_snapshot.scanner import scan_worktree
from magirunes.bridges.workspace_snapshot.service import SnapshotService

__all__ = [
    "SnapshotEngine",
    "SnapshotService",
    "apply",
    "scan_worktree",
]
