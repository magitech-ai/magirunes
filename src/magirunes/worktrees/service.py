"""Git worktree lifecycle service using sibling ``../<repo>.worktrees/<slug>``."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar

from animas import Context, Service

_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

GitRunner = Callable[[str, Sequence[str]], Awaitable[tuple[int, str, str]]]


def validate_slug(slug: str) -> str:
    """Validate and normalize a worktree slug for safe sibling directory creation."""
    cleaned = slug.strip()
    if not cleaned or ".." in cleaned or not _SLUG_RE.fullmatch(cleaned):
        raise ValueError(
            f"invalid worktree slug {slug!r}: expected 1-64 chars in [A-Za-z0-9._-]"
        )
    return cleaned


async def _default_git_runner(cwd: str, args: Sequence[str]) -> tuple[int, str, str]:
    """Run ``git`` in *cwd* and capture ``(returncode, stdout, stderr)``."""
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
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


def parse_porcelain_worktrees(
    output: str,
    current_root: str,
) -> list[dict[str, Any]]:
    """Parse ``git worktree list --porcelain`` output into structured entries."""
    current_resolved = str(Path(current_root).resolve())
    entries: list[dict[str, Any]] = []
    block: dict[str, Any] = {}

    def _flush() -> None:
        if not block or "path" not in block:
            return
        wt_path = str(Path(block["path"]).resolve())
        branch_ref = block.get("branch", "")
        branch = (
            branch_ref.removeprefix("refs/heads/")
            if isinstance(branch_ref, str)
            else ""
        )
        entries.append(
            {
                "path": wt_path,
                "head": block.get("head", ""),
                "branch": branch or ("detached" if block.get("detached") else ""),
                "slug": Path(wt_path).name,
                "isMain": len(entries) == 0,
                "isCurrent": wt_path == current_resolved,
            }
        )

    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            _flush()
            block = {}
            continue
        if line.startswith("worktree "):
            block["path"] = line[len("worktree ") :].strip()
        elif line.startswith("HEAD "):
            block["head"] = line[len("HEAD ") :].strip()
        elif line.startswith("branch "):
            block["branch"] = line[len("branch ") :].strip()
        elif line == "detached":
            block["detached"] = True
    _flush()
    return entries


class WorktreeService(Service):
    """Manage git worktrees and session working-directory transitions."""

    provide = "worktrees"
    inject: ClassVar[list[str]] = ["workingDirectory"]

    def __init__(self, ctx: Context, config: Mapping[str, Any] | None = None) -> None:
        super().__init__(ctx, "worktrees")
        cfg = dict(config or {})
        worktrees_dir = cfg.get("worktrees_dir")
        self._worktrees_dir: str | None = (
            str(worktrees_dir).strip()
            if isinstance(worktrees_dir, str) and worktrees_dir.strip()
            else None
        )
        prefix = cfg.get("branch_prefix", "wt/")
        self._branch_prefix: str = str(prefix) if isinstance(prefix, str) else "wt/"
        self._write_session_marker: bool = bool(cfg.get("session_marker", True))
        runner = cfg.get("git_runner")
        self._run_git: GitRunner = runner if callable(runner) else _default_git_runner

    def _target_path_for(self, main_root: str, slug: str) -> Path:
        root_path = Path(main_root).resolve()
        if self._worktrees_dir is not None:
            return Path(self._worktrees_dir).expanduser().resolve() / slug
        return root_path.parent / f"{root_path.name}.worktrees" / slug

    async def _git(self, cwd: str, *args: str) -> str:
        rc, out, err = await self._run_git(cwd, args)
        if rc != 0:
            msg = err.strip() or out.strip() or f"git {' '.join(args)} failed"
            raise RuntimeError(msg)
        return out

    async def repo_root(self, cwd: str) -> str:
        """Return the resolved git toplevel for *cwd*."""
        out = await self._git(cwd, "rev-parse", "--show-toplevel")
        return str(Path(out.strip()).resolve())

    async def list_worktrees(self, cwd: str) -> dict[str, Any]:
        """List all git worktrees anchored at the repository containing *cwd*."""
        top = await self.repo_root(cwd)
        out = await self._git(top, "worktree", "list", "--porcelain")
        entries = parse_porcelain_worktrees(out, top)
        current = next((w for w in entries if w["isCurrent"]), None)
        return {
            "cwd": cwd,
            "repoRoot": entries[0]["path"] if entries else top,
            "currentPath": current["path"] if current is not None else top,
            "isWorktree": bool(current is not None and not current["isMain"]),
            "worktrees": entries,
        }

    async def is_active_worktree(
        self,
        cwd: str,
        *,
        name: str | None = None,
        branch: str | None = None,
    ) -> bool:
        """Return whether *cwd* is currently inside a linked (non-main) worktree."""
        try:
            listing = await self.list_worktrees(cwd)
        except (RuntimeError, OSError):
            return False
        current = next((w for w in listing["worktrees"] if w["isCurrent"]), None)
        if current is None or current["isMain"]:
            return False
        if name is not None and current["slug"] != name:
            return False
        return not (branch is not None and current["branch"] != branch)

    def _session_cwd(self, session: Any) -> str:
        return str(self.ctx.workingDirectory.get(session))

    async def create(
        self,
        agent: Any,
        *,
        slug: str,
        base_ref: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        """Create a worktree at ``../<repo>.worktrees/<slug>`` and enter it."""
        clean_slug = validate_slug(slug)
        cwd = self._session_cwd(agent.session)
        listing = await self.list_worktrees(cwd)
        main_root = str(listing["repoRoot"])
        target_path = self._target_path_for(main_root, clean_slug)
        if target_path.exists():
            raise RuntimeError(f"worktree path already exists: {target_path}")
        target_path.parent.mkdir(parents=True, exist_ok=True)
        resolved_branch = (
            branch.strip()
            if isinstance(branch, str) and branch.strip()
            else f"{self._branch_prefix}{clean_slug}"
        )

        # Attach existing local branch if present; otherwise create a new branch.
        rc, _out, _err = await self._run_git(
            main_root,
            ("show-ref", "--verify", "--quiet", f"refs/heads/{resolved_branch}"),
        )
        args: list[str] = ["worktree", "add"]
        if rc == 0:
            args.extend([str(target_path), resolved_branch])
        else:
            args.extend(["-b", resolved_branch, str(target_path)])
            if isinstance(base_ref, str) and base_ref.strip():
                args.append(base_ref.strip())
        await self._git(main_root, *args)

        session_id = str(getattr(getattr(agent, "session", None), "id", "") or "")
        if self._write_session_marker and session_id:
            (target_path / ".session").write_text(f"{session_id}\n", encoding="utf-8")

        new_cwd = await self.ctx.workingDirectory.set(agent, str(target_path))
        return {
            "path": new_cwd,
            "cwd": new_cwd,
            "branch": resolved_branch,
            "slug": clean_slug,
            "created": True,
        }

    def _find_entry(
        self, entries: Sequence[Mapping[str, Any]], target: str
    ) -> Mapping[str, Any] | None:
        raw = target.strip()
        if not raw:
            return None
        resolved_target = str(Path(raw).expanduser().resolve())
        for entry in entries:
            if (
                entry["slug"] == raw
                or entry["branch"] == raw
                or entry["path"] == raw
                or entry["path"] == resolved_target
            ):
                return entry
        return None

    async def enter(self, agent: Any, target: str) -> dict[str, Any]:
        """Switch the session working directory into an existing worktree *target*."""
        cwd = self._session_cwd(agent.session)
        listing = await self.list_worktrees(cwd)
        entry = self._find_entry(listing["worktrees"], target)
        if entry is None:
            raise ValueError(f"worktree not found: {target}")
        new_cwd = await self.ctx.workingDirectory.set(agent, str(entry["path"]))
        return {
            "path": new_cwd,
            "cwd": new_cwd,
            "branch": entry["branch"],
            "slug": entry["slug"],
            "entered": True,
        }

    async def enter_or_create(
        self,
        agent: Any,
        *,
        name: str | None = None,
        base_ref: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        """Enter an existing worktree matching *name* or *branch*, or create one."""
        raw_slug = (
            name
            if isinstance(name, str) and name.strip()
            else (
                re.sub(r"[^A-Za-z0-9._-]+", "-", (branch or "").strip()).strip(".-")
                or "worktree"
            )
        )
        clean_slug = validate_slug(raw_slug)
        cwd = self._session_cwd(agent.session)
        listing = await self.list_worktrees(cwd)
        match = self._find_entry(listing["worktrees"], clean_slug)
        if match is None and isinstance(branch, str) and branch.strip():
            match = self._find_entry(listing["worktrees"], branch.strip())
        if match is not None:
            entered = await self.enter(agent, str(match["path"]))
            return {**entered, "created": False}
        return await self.create(
            agent, slug=clean_slug, base_ref=base_ref, branch=branch
        )

    async def _remove_worktree_dir(
        self, main_root: str, wt_path: str, *, force: bool = False
    ) -> None:
        marker = Path(wt_path) / ".session"
        saved_marker: str | None = None
        if marker.is_file():
            saved_marker = marker.read_text(encoding="utf-8")
            marker.unlink()
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(wt_path)
        try:
            await self._git(main_root, *args)
        except Exception:
            if saved_marker is not None:
                marker.write_text(saved_marker, encoding="utf-8")
            raise

    async def exit(self, agent: Any, *, remove: bool = False) -> dict[str, Any]:
        """Return to the main checkout worktree and optionally remove this worktree."""
        cwd = self._session_cwd(agent.session)
        listing = await self.list_worktrees(cwd)
        entries = listing["worktrees"]
        main_entry = next((e for e in entries if e["isMain"]), entries[0])
        current_entry = next((e for e in entries if e["isCurrent"]), None)
        new_cwd = await self.ctx.workingDirectory.set(agent, str(main_entry["path"]))
        removed_path: str | None = None
        if remove and current_entry is not None and not current_entry["isMain"]:
            wt_path = str(current_entry["path"])
            await self._remove_worktree_dir(str(main_entry["path"]), wt_path)
            removed_path = wt_path
        return {
            "path": new_cwd,
            "cwd": new_cwd,
            "exited": True,
            "removed": removed_path,
        }

    async def remove(
        self, cwd: str, target: str, *, force: bool = False
    ) -> dict[str, Any]:
        """Remove a non-main worktree identified by *target* (slug, branch, or path)."""
        listing = await self.list_worktrees(cwd)
        main_root = str(listing["repoRoot"])
        entry = self._find_entry(listing["worktrees"], target)
        if entry is None:
            raise ValueError(f"worktree not found: {target}")
        if entry["isMain"]:
            raise ValueError("cannot remove the main checkout worktree")
        await self._remove_worktree_dir(main_root, str(entry["path"]), force=force)
        return {"removed": entry["path"], "slug": entry["slug"]}


__all__ = [
    "GitRunner",
    "WorktreeService",
    "parse_porcelain_worktrees",
    "validate_slug",
]
