"""Tests for WorktreeService (ctx.worktrees) and enter/exit_worktree tools."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from animas import Context
from magimoire import create_harness
from magimoire.session.events import ToolCallData

from magirunes.tools.worktree.component import (
    _resolve_agent,
)
from magirunes.tools.worktree.component import (
    apply as apply_worktree_tools,
)
from magirunes.worktrees import (
    WorktreeService,
    parse_porcelain_worktrees,
    validate_slug,
)
from magirunes.worktrees import (
    apply as apply_worktrees,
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


def test_validate_slug_and_parse_porcelain() -> None:
    assert validate_slug(" feat-1.2_a ") == "feat-1.2_a"
    for bad in ("", "   ", "../escape", "a/b", ".hidden"):
        with pytest.raises(ValueError, match="invalid worktree slug"):
            validate_slug(bad)

    raw = (
        "worktree /tmp/repo\n"
        "HEAD 1111\n"
        "branch refs/heads/main\n\n"
        "worktree /tmp/repo.worktrees/wt1\n"
        "HEAD 2222\n"
        "detached\n"
    )
    parsed = parse_porcelain_worktrees(raw, "/tmp/repo.worktrees/wt1")
    assert len(parsed) == 2
    assert parsed[0]["isMain"] is True
    assert parsed[0]["isCurrent"] is False
    assert parsed[0]["branch"] == "main"
    assert parsed[1]["isMain"] is False
    assert parsed[1]["isCurrent"] is True
    assert parsed[1]["branch"] == "detached"
    assert parse_porcelain_worktrees("HEAD 123\n", "/tmp") == []


@pytest.mark.asyncio
async def test_worktree_tools_and_enter_exit_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "myrepo"
    _init_git_repo(repo)
    monkeypatch.chdir(repo)
    ctx = create_harness(storage_dir=tmp_path / "sessions")
    await ctx.flush()
    await apply_worktrees(ctx)
    apply_worktree_tools(ctx)
    await ctx.flush()

    handle = await ctx.agents.create({"sessionId": "wt-sess-1"})
    agent = handle["agent"]
    try:
        wt_svc = ctx.worktrees
        assert isinstance(wt_svc, WorktreeService)
        assert await wt_svc.is_active_worktree(str(repo)) is False
        assert await wt_svc.is_active_worktree(str(tmp_path / "not-a-repo")) is False

        bad_enter = await ctx.tools.execute(
            ToolCallData(call_id="c0", name="enter_worktree", arguments={"slug": ""}),
            session=agent.session,
        )
        assert bad_enter.is_error is True

        raw_enter = await ctx.agents.with_initiator(
            agent,
            lambda: ctx.tools.execute(
                ToolCallData(
                    call_id="c1",
                    name="enter_worktree",
                    arguments={"slug": "fix-1", "baseRef": "HEAD"},
                ),
                session=agent.session,
            ),
        )
        assert raw_enter.is_error is False
        entered = json.loads(raw_enter.content)
        wt_path = repo.parent / "myrepo.worktrees" / "fix-1"
        assert Path(entered["path"]).resolve() == wt_path.resolve()
        assert entered["branch"] == "wt/fix-1"
        assert entered["created"] is True
        marker = (wt_path / ".session").read_text(encoding="utf-8").strip()
        assert marker == "wt-sess-1"
        cur_cwd = Path(ctx.workingDirectory.get(agent.session)).resolve()
        assert cur_cwd == wt_path.resolve()
        assert await wt_svc.is_active_worktree(str(wt_path)) is True
        assert await wt_svc.is_active_worktree(str(wt_path), name="other") is False
        assert await wt_svc.is_active_worktree(str(wt_path), branch="other") is False
        assert (
            await wt_svc.is_active_worktree(
                str(wt_path), name="fix-1", branch="wt/fix-1"
            )
            is True
        )

        # Re-entering same worktree via enter_or_create sets created=False
        re_ent = await wt_svc.enter_or_create(agent, name="fix-1", branch="wt/fix-1")
        assert re_ent["created"] is False

        raw_exit = await ctx.agents.with_initiator(
            agent,
            lambda: ctx.tools.execute(
                ToolCallData(
                    call_id="c2",
                    name="exit_worktree",
                    arguments={"remove": False},
                ),
                session=agent.session,
            ),
        )
        assert raw_exit.is_error is False
        exited = json.loads(raw_exit.content)
        assert Path(exited["path"]).resolve() == repo.resolve()
        assert exited["removed"] is None
    finally:
        await handle["dispose"]()


@pytest.mark.asyncio
async def test_worktree_remove_reattach_and_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo2"
    _init_git_repo(repo)
    monkeypatch.chdir(repo)
    ctx = create_harness(storage_dir=tmp_path / "sessions2")
    await ctx.flush()
    await apply_worktrees(ctx)
    await ctx.flush()

    handle = await ctx.agents.create({"sessionId": "wt-sess-2"})
    agent = handle["agent"]
    try:
        wt_svc = ctx.worktrees
        created = await wt_svc.create(agent, slug="fix-2")
        wt_path = Path(created["path"])
        assert wt_path.is_dir()

        with pytest.raises(RuntimeError, match="already exists"):
            await wt_svc.create(agent, slug="fix-2")
        with pytest.raises(ValueError, match="worktree not found"):
            await wt_svc.enter(agent, "nonexistent")
        with pytest.raises(ValueError, match="worktree not found"):
            await wt_svc.enter(agent, "")

        # Branch-only enter_or_create match (different slug, same branch)
        entered_by_branch = await wt_svc.enter_or_create(
            agent, name="alias-name", branch="wt/fix-2"
        )
        assert entered_by_branch["created"] is False

        exited_removed = await wt_svc.exit(agent, remove=True)
        assert Path(str(exited_removed["removed"])).resolve() == wt_path.resolve()
        assert not wt_path.exists()

        # Re-create reattaching existing local branch wt/fix-2 (rc == 0 path)
        recreated = await wt_svc.create(agent, slug="fix-2", branch="wt/fix-2")
        assert recreated["branch"] == "wt/fix-2"
        assert (wt_path / ".session").is_file()

        with pytest.raises(ValueError, match="worktree not found"):
            await wt_svc.remove(str(repo), "missing")
        with pytest.raises(ValueError, match="cannot remove the main"):
            await wt_svc.remove(str(repo), "main")
        # Remove .session beforehand to cover already-unlinked path with force=False
        (wt_path / ".session").unlink()
        removed = await wt_svc.remove(str(repo), "fix-2", force=False)
        assert removed["slug"] == "fix-2"

        await ctx.workingDirectory.set(agent, str(repo))
        # Now create + force-remove with .session present
        await wt_svc.create(agent, slug="fix-3")
        await ctx.workingDirectory.set(agent, str(repo))
        removed3 = await wt_svc.remove(str(repo), "fix-3", force=True)
        assert removed3["slug"] == "fix-3"
    finally:
        await handle["dispose"]()

    with pytest.raises(RuntimeError, match="active agent session"):
        _resolve_agent(ctx, {})
    with pytest.raises(RuntimeError, match="active agent session"):
        _resolve_agent(Context(), {})


@pytest.mark.asyncio
async def test_worktree_no_session_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo_nm"
    _init_git_repo(repo)
    monkeypatch.chdir(repo)
    ctx = create_harness(storage_dir=tmp_path / "sessions_nm")
    await ctx.flush()
    await apply_worktrees(ctx)
    await ctx.flush()
    handle = await ctx.agents.create({"sessionId": "wt-nm"})
    agent = handle["agent"]
    try:
        # Branch with slash normalizes slug and preserves .session on failed remove
        slashed = await ctx.worktrees.enter_or_create(agent, branch="feat/slash-1")
        assert slashed["slug"] == "feat-slash-1"
        slash_path = Path(slashed["path"])
        (slash_path / "untracked.txt").write_text("dirty\n", encoding="utf-8")
        await ctx.workingDirectory.set(agent, str(repo))
        with pytest.raises(RuntimeError):
            await ctx.worktrees.remove(str(repo), "feat-slash-1", force=False)
        assert (slash_path / ".session").read_text(encoding="utf-8").strip() == "wt-nm"
        await ctx.worktrees.remove(str(repo), "feat-slash-1", force=True)

        no_marker_svc = WorktreeService(ctx, {"session_marker": False})
        nm = await no_marker_svc.create(agent, slug="fix-nm")
        nm_path = Path(nm["path"])
        assert not (nm_path / ".session").exists()
        (nm_path / "dirty.txt").write_text("x\n", encoding="utf-8")
        await ctx.workingDirectory.set(agent, str(repo))
        with pytest.raises(RuntimeError):
            await no_marker_svc.remove(str(repo), "fix-nm", force=False)
        await no_marker_svc.remove(str(repo), "fix-nm", force=True)
    finally:
        await handle["dispose"]()


@pytest.mark.asyncio
async def test_worktree_configured_dir_runner_errors_and_no_agent_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_dir = tmp_path / "custom-wts"
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    monkeypatch.chdir(repo)
    ctx = create_harness(storage_dir=tmp_path / "sessions")
    await ctx.flush()

    async def failing_runner(_cwd: str, args: Any) -> tuple[int, str, str]:
        if args[0] == "rev-parse":
            return (1, "", "git rev-parse boom")
        return (1, "out-fail", "")

    svc = WorktreeService(
        Context(),
        {
            "worktrees_dir": str(custom_dir),
            "branch_prefix": "custom/",
            "session_marker": False,
            "git_runner": failing_runner,
        },
    )
    assert svc._target_path_for(str(repo), "s1") == custom_dir.resolve() / "s1"
    with pytest.raises(RuntimeError, match="git rev-parse boom"):
        await svc.repo_root(str(repo))

    await apply_worktrees(ctx, worktrees_dir=str(custom_dir))
    apply_worktree_tools(ctx)
    await ctx.flush()

    handle = await ctx.agents.create({"sessionId": "wt-fallback"})
    agent = handle["agent"]
    try:
        res = await ctx.tools.execute(
            ToolCallData(
                call_id="c3",
                name="enter_worktree",
                arguments={"slug": "via-list", "branch": "wt/via-list"},
            ),
            session=agent.session,
        )
        assert res.is_error is False
        data = json.loads(res.content)
        assert Path(data["path"]).resolve() == (custom_dir / "via-list").resolve()
        await ctx.worktrees.exit(agent, remove=True)

        detached_session = ctx.sessions.create("detached-s")
        err_detached = await ctx.tools.execute(
            ToolCallData(call_id="c4", name="exit_worktree", arguments={}),
            session=detached_session,
        )
        assert err_detached.is_error is True
        assert "active agent session" in err_detached.content
    finally:
        await handle["dispose"]()

    svc_real = WorktreeService(ctx)
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(RuntimeError):
        await svc_real.repo_root(str(empty_dir))
