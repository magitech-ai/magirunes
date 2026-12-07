"""``enter_worktree`` and ``exit_worktree`` agent tools backed by ``ctx.worktrees``."""

from __future__ import annotations

import json
from typing import Any

from animas import Context
from magimoire.tools.schema import ToolArgsError, define_tool


def _resolve_agent(ctx: Context, run_ctx: Any) -> Any:
    """Resolve the active Agent for *run_ctx*'s session."""
    session = run_ctx.get("session") if isinstance(run_ctx, dict) else None
    agents = ctx.get("agents", None, strict=False)
    if agents is not None:
        current = agents.current_initiator()
        if current is not None and (session is None or current.session is session):
            return current
        if session is not None:
            for candidate in agents.list():
                if candidate.session is session:
                    return candidate
    raise RuntimeError("worktree tools require an active agent session")


async def _enter_worktree(ctx: Context, args: dict[str, Any], run_ctx: Any) -> str:
    slug = args.get("slug")
    if not isinstance(slug, str) or not slug.strip():
        raise ToolArgsError(["slug must be a non-empty string"])
    base_ref = args.get("baseRef")
    branch = args.get("branch")
    agent = _resolve_agent(ctx, run_ctx)
    result = await ctx.worktrees.enter_or_create(
        agent,
        name=slug.strip(),
        base_ref=str(base_ref).strip()
        if isinstance(base_ref, str) and base_ref.strip()
        else None,
        branch=str(branch).strip()
        if isinstance(branch, str) and branch.strip()
        else None,
    )
    return json.dumps(result)


async def _exit_worktree(ctx: Context, args: dict[str, Any], run_ctx: Any) -> str:
    remove = bool(args.get("remove", False))
    agent = _resolve_agent(ctx, run_ctx)
    result = await ctx.worktrees.exit(agent, remove=remove)
    return json.dumps(result)


def apply(ctx: Context, **kwargs: Any) -> None:
    """Register ``enter_worktree`` and ``exit_worktree`` tools on *ctx.tools*."""
    del kwargs
    ctx.tools.register(
        define_tool(
            name="enter_worktree",
            description=(
                "Create or enter an isolated sibling git worktree at "
                "`../<repo>.worktrees/<slug>` and switch the working directory."
            ),
            parameters={
                "slug": {
                    "type": "string",
                    "required": True,
                    "description": "Worktree directory slug under ../<repo>.worktrees/",
                },
                "baseRef": {
                    "type": "string",
                    "description": "Optional git ref to branch from when creating",
                },
                "branch": {
                    "type": "string",
                    "description": "Optional branch name (defaults to wt/<slug>)",
                },
            },
            output={
                "schema": {"type": "string"},
                "render": lambda _args, value: [{"type": "text", "text": str(value)}],
            },
            execute=lambda args, run_ctx: _enter_worktree(ctx, args, run_ctx),
            presentCall=lambda args: {
                "card": "generic",
                "title": f"Enter worktree {args.get('slug', '')}".strip(),
                "kind": "other",
                "rawInput": args,
            },
        )
    )
    ctx.tools.register(
        define_tool(
            name="exit_worktree",
            description=(
                "Switch the working directory back to the main checkout worktree "
                "and optionally remove the linked worktree."
            ),
            parameters={
                "remove": {
                    "type": "boolean",
                    "description": "Remove the linked worktree after exiting",
                }
            },
            output={
                "schema": {"type": "string"},
                "render": lambda _args, value: [{"type": "text", "text": str(value)}],
            },
            execute=lambda args, run_ctx: _exit_worktree(ctx, args, run_ctx),
            presentCall=lambda args: {
                "card": "generic",
                "title": "Exit worktree",
                "kind": "other",
                "rawInput": args,
            },
        )
    )


apply.inject = ["tools", "worktrees"]  # type: ignore[attr-defined]

__all__ = ["apply"]
