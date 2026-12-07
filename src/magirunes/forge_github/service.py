"""GitHub Forge service backed by ``git`` and ``gh`` CLI."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from animas import Context, Service

from magirunes.worktrees.service import parse_porcelain_worktrees

CommandRunner = Callable[[str, Sequence[str]], Awaitable[tuple[int, str, str]]]


async def _default_command_runner(
    cwd: str, argv: Sequence[str]
) -> tuple[int, str, str]:
    """Execute *argv* inside *cwd* and return ``(returncode, stdout, stderr)``."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_b, err_b = await proc.communicate()
    return (
        int(proc.returncode or 0),
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
    )


def parse_porcelain_status(output: str) -> list[dict[str, str]]:
    """Parse ``git status --porcelain`` output into ``{status, path}`` entries."""
    items: list[dict[str, str]] = []
    for raw in output.splitlines():
        if len(raw) < 4:
            continue
        status = raw[:2].strip() or "?"
        path = raw[3:].strip()
        if path:
            items.append({"status": status, "path": path})
    return items


def _normalize_checks(raw_rollup: Any) -> list[dict[str, str]]:
    if not isinstance(raw_rollup, list):
        return []
    checks: list[dict[str, str]] = []
    for item in raw_rollup:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or item.get("context") or "check")
        status = str(item.get("status") or "")
        conclusion = str(
            item.get("conclusion") or item.get("state") or status or "PENDING"
        )
        checks.append(
            {
                "name": name,
                "status": status,
                "conclusion": conclusion,
            }
        )
    return checks


class GitHubForgeService(Service):
    """Inspect repository checkout, worktrees, dirty state, and PR CI via ``gh``."""

    provide = "githubForge"

    def __init__(self, ctx: Context, config: Mapping[str, Any] | None = None) -> None:
        super().__init__(ctx, "githubForge")
        cfg = dict(config or {})
        runner = cfg.get("command_runner")
        self._run_cmd: CommandRunner = (
            runner if callable(runner) else _default_command_runner
        )
        which_fn = cfg.get("which")
        self._which: Callable[[str], str | None] = (
            which_fn if callable(which_fn) else shutil.which
        )

    async def inspect_workspace(self, cwd: str) -> dict[str, Any]:
        """Collect checkout branch, dirty files, worktrees, and current PR status."""
        rc_top, out_top, err_top = await self._run_cmd(
            cwd, ("git", "rev-parse", "--show-toplevel")
        )
        if rc_top != 0:
            return {
                "cwd": cwd,
                "isGitRepo": False,
                "branch": "",
                "dirty": [],
                "worktrees": [],
                "ghAvailable": self._which("gh") is not None,
                "pullRequest": None,
                "error": err_top.strip() or out_top.strip() or "not a git repository",
            }
        top = out_top.strip()
        _, out_branch, _ = await self._run_cmd(
            top, ("git", "rev-parse", "--abbrev-ref", "HEAD")
        )
        _, out_status, _ = await self._run_cmd(top, ("git", "status", "--porcelain"))
        _, out_wt, _ = await self._run_cmd(
            top, ("git", "worktree", "list", "--porcelain")
        )
        worktrees = parse_porcelain_worktrees(out_wt, top)
        dirty = parse_porcelain_status(out_status)

        gh_available = self._which("gh") is not None
        pr_info: dict[str, Any] | None = None
        if gh_available:
            rc_pr, out_pr, _ = await self._run_cmd(
                top,
                (
                    "gh",
                    "pr",
                    "view",
                    "--json",
                    "number,title,url,state,mergeable,reviewDecision,headRefName,baseRefName,statusCheckRollup",
                ),
            )
            if rc_pr == 0 and out_pr.strip():
                try:
                    raw_pr = json.loads(out_pr)
                except ValueError:
                    raw_pr = None
                if isinstance(raw_pr, Mapping):
                    pr_info = {
                        "number": raw_pr.get("number"),
                        "title": raw_pr.get("title", ""),
                        "url": raw_pr.get("url", ""),
                        "state": raw_pr.get("state", ""),
                        "mergeable": raw_pr.get("mergeable", ""),
                        "reviewDecision": raw_pr.get("reviewDecision", ""),
                        "headRefName": raw_pr.get("headRefName", ""),
                        "baseRefName": raw_pr.get("baseRefName", ""),
                        "checks": _normalize_checks(raw_pr.get("statusCheckRollup")),
                    }

        return {
            "cwd": cwd,
            "isGitRepo": True,
            "repoRoot": top,
            "branch": out_branch.strip(),
            "dirty": dirty,
            "worktrees": worktrees,
            "ghAvailable": gh_available,
            "pullRequest": pr_info,
        }

    async def rerun_failed_checks(
        self,
        cwd: str,
        *,
        pr_number: int | None = None,
    ) -> dict[str, Any]:
        """Trigger ``gh run rerun --failed`` on failed runs for the current branch."""
        if self._which("gh") is None:
            raise RuntimeError("gh CLI is not available on PATH")
        rc_runs, out_runs, err_runs = await self._run_cmd(
            cwd,
            (
                "gh",
                "run",
                "list",
                "--status",
                "failure",
                "--limit",
                "5",
                "--json",
                "databaseId,headBranch",
            ),
        )
        if rc_runs != 0:
            msg = err_runs.strip() or out_runs.strip() or "gh run list failed"
            raise RuntimeError(msg)
        try:
            runs = json.loads(out_runs) if out_runs.strip() else []
        except ValueError as exc:
            raise RuntimeError(f"invalid gh run list output: {exc}") from exc
        if not isinstance(runs, list):
            runs = []

        rerun_ids: list[int] = []
        for run in runs:
            if not isinstance(run, Mapping):
                continue
            run_id = run.get("databaseId")
            if isinstance(run_id, bool) or not isinstance(run_id, int):
                continue
            rc_re, _out_re, _err_re = await self._run_cmd(
                cwd, ("gh", "run", "rerun", str(run_id), "--failed")
            )
            if rc_re == 0:
                rerun_ids.append(run_id)
        return {"ok": True, "prNumber": pr_number, "rerunRunIds": rerun_ids}


__all__ = ["CommandRunner", "GitHubForgeService", "parse_porcelain_status"]
