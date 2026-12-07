"""Tests for GitHubForgeService (ctx.githubForge)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from animas import Context

from magirunes.forge_github import (
    GitHubForgeService,
    apply,
    parse_porcelain_status,
)


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    (repo_dir / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True)


def test_parse_porcelain_status() -> None:
    raw = "\n M src/a.py\n?? new.py\nM   \n   \n"
    assert parse_porcelain_status(raw) == [
        {"status": "M", "path": "src/a.py"},
        {"status": "??", "path": "new.py"},
    ]


@pytest.mark.asyncio
async def test_forge_inspect_and_rerun_happy_path(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "dirty.txt").write_text("x", encoding="utf-8")

    ctx = Context()
    await apply(ctx, which=lambda _name: None)
    forge: GitHubForgeService = ctx.githubForge
    non_git = tmp_path / "non-git"
    non_git.mkdir()
    res_non = await forge.inspect_workspace(str(non_git))
    assert res_non["isGitRepo"] is False
    assert res_non["ghAvailable"] is False
    res_no_gh_repo = await forge.inspect_workspace(str(repo))
    assert res_no_gh_repo["isGitRepo"] is True
    assert res_no_gh_repo["pullRequest"] is None
    with pytest.raises(RuntimeError, match="gh CLI is not available"):
        await forge.rerun_failed_checks(str(repo))

    pr_payload = {
        "number": 42,
        "title": "Ship P1",
        "url": "https://github.com/org/repo/pull/42",
        "state": "OPEN",
        "mergeable": "MERGEABLE",
        "reviewDecision": "APPROVED",
        "headRefName": "feat/p1",
        "baseRefName": "main",
        "statusCheckRollup": [
            "skip-non-dict",
            {"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"context": "lint", "state": "PENDING"},
        ],
    }

    async def fake_runner(cwd: str, argv: Any) -> tuple[int, str, str]:
        if argv[0] == "git":
            proc = subprocess.run(
                list(argv), cwd=cwd, text=True, capture_output=True, check=False
            )
            return (proc.returncode, proc.stdout, proc.stderr)
        if argv[:3] == ("gh", "pr", "view"):
            return (0, json.dumps(pr_payload), "")
        if argv[:3] == ("gh", "run", "list"):
            payload = [
                "skip",
                {"databaseId": True},
                {"databaseId": 1001},
                {"databaseId": 1002},
            ]
            return (0, json.dumps(payload), "")
        if argv[:3] == ("gh", "run", "rerun"):
            return (0 if argv[3] == "1001" else 1, "", "")
        return (1, "", "unexpected")

    forge_gh = GitHubForgeService(
        Context(),
        {"which": lambda _n: "/usr/bin/gh", "command_runner": fake_runner},
    )
    inspected = await forge_gh.inspect_workspace(str(repo))
    assert inspected["isGitRepo"] is True
    assert inspected["branch"] == "main"
    assert inspected["dirty"] == [{"status": "??", "path": "dirty.txt"}]
    assert len(inspected["worktrees"]) == 1
    assert inspected["pullRequest"]["number"] == 42
    assert len(inspected["pullRequest"]["checks"]) == 2
    rerun = await forge_gh.rerun_failed_checks(str(repo), pr_number=42)
    assert rerun == {"ok": True, "prNumber": 42, "rerunRunIds": [1001]}


@pytest.mark.asyncio
async def test_forge_gh_error_and_malformed_json_edges(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    mode = "bad_json_pr"

    async def edge_runner(_cwd: str, argv: Any) -> tuple[int, str, str]:
        if argv[0] == "git":
            return (0, str(repo), "")
        if argv[:3] == ("gh", "pr", "view"):
            if mode == "bad_json_pr":
                return (0, "{not-json", "")
            if mode == "pr_fail":
                return (1, "", "no pr")
            if mode == "pr_non_dict":
                return (0, "[]", "")
            if mode == "pr_empty":
                return (0, "   ", "")
            return (0, json.dumps({"number": 1, "statusCheckRollup": "bad"}), "")
        if argv[:3] == ("gh", "run", "list"):
            if mode == "runs_fail":
                return (1, "", "list failed")
            if mode == "runs_bad_json":
                return (0, "{bad", "")
            return (0, json.dumps({"not": "a-list"}), "")
        return (1, "", "")

    edge_forge = GitHubForgeService(
        Context(),
        {"which": lambda _n: "/usr/bin/gh", "command_runner": edge_runner},
    )
    assert (await edge_forge.inspect_workspace(str(repo)))["pullRequest"] is None
    mode = "pr_fail"
    assert (await edge_forge.inspect_workspace(str(repo)))["pullRequest"] is None
    mode = "pr_non_dict"
    assert (await edge_forge.inspect_workspace(str(repo)))["pullRequest"] is None
    mode = "pr_empty"
    assert (await edge_forge.inspect_workspace(str(repo)))["pullRequest"] is None
    mode = "bad_rollup"
    res_bad_rollup = await edge_forge.inspect_workspace(str(repo))
    assert res_bad_rollup["pullRequest"]["checks"] == []

    mode = "runs_fail"
    with pytest.raises(RuntimeError, match="list failed"):
        await edge_forge.rerun_failed_checks(str(repo))
    mode = "runs_bad_json"
    with pytest.raises(RuntimeError, match="invalid gh run list"):
        await edge_forge.rerun_failed_checks(str(repo))
    mode = "runs_non_list"
    assert (await edge_forge.rerun_failed_checks(str(repo)))["rerunRunIds"] == []
