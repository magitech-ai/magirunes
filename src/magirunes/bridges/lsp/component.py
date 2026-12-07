"""Animas component entry point for Language Server Protocol (LSP) diagnostics."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from animas import Context
from magimoire.tools.schema import define_tool
from magimoire.tools.service import ToolCallData

from magirunes.bridges.lsp.service import LspService


def _extract_tool_call(arg1: Any, arg2: Any) -> tuple[bool, str, Mapping[str, Any]]:
    """Extract (is_pipeline_view, tool_name, arguments) for Phase 2 & 3 hooks."""
    if isinstance(arg1, Mapping):
        args = arg1.get("arguments")
        return (
            True,
            str(arg1.get("name", "")),
            args if isinstance(args, Mapping) else {},
        )
    args = getattr(arg2, "arguments", {})
    return (
        False,
        str(getattr(arg2, "name", "")),
        args if isinstance(args, Mapping) else {},
    )


def _attach_diagnostics(res: Any, *, is_pipeline_view: bool, diag_text: str) -> Any:
    """Attach LSP diagnostics cleanly to Phase 3 dicts or Phase 2 outputs."""
    if is_pipeline_view and isinstance(res, dict):
        updated = dict(res)
        if "kind" in updated:
            contexts = list(updated.get("additionalContexts") or [])
            contexts.append(
                {
                    "role": "user",
                    "content": [{"type": "text", "text": diag_text}],
                    "source": {"kind": "lsp-diagnostics", "form": "notice"},
                }
            )
            updated["additionalContexts"] = contexts
            return updated
        content = list(updated.get("content") or [])
        content.append({"type": "text", "text": f"\n\n{diag_text}"})
        updated["content"] = content
        return updated
    return f"{res}\n\n{diag_text}"


def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> LspService:
    """Mounts the LSP bridge service, diagnostics hook, and navigation tools."""
    cfg = {**(config or {}), **kwargs}
    root = Path(cfg.get("workspace_root") or Path.cwd()).resolve()
    service = LspService(ctx, {"workspace_root": root})

    # Register disposer effect
    ctx.effect(lambda: service.stop_all)

    # 1. Post-execute diagnostics waterfall hook
    async def _post_execute_diagnostics(
        arg1: Any,
        arg2: ToolCallData | Mapping[str, Any],
        next_fn: Callable[..., Any],
    ) -> Any:
        res = await next_fn(arg1, arg2)
        is_pipeline_view, tool_name, arguments = _extract_tool_call(arg1, arg2)
        if tool_name not in ("edit_file", "write_file", "edit", "write"):
            return res

        path_val = arguments.get("path")
        if not path_val:
            return res

        file_path = Path(str(path_val))
        if not file_path.is_absolute():
            file_path = root / file_path

        if not file_path.is_file():
            return res

        client = await service.get_or_create_client(file_path.suffix.lower())
        if client is None:
            return res

        try:
            content = file_path.read_text(encoding="utf-8")
        except OSError:
            return res

        try:
            await client.notify_document(file_path, content)
            uri = file_path.resolve().as_uri()
            diagnostics = await client.wait_for_diagnostics(
                uri, debounce_ms=150, timeout_ms=3000
            )
            diag_text = service.format_diagnostics(diagnostics, str(path_val))
            if diag_text:
                return _attach_diagnostics(
                    res, is_pipeline_view=is_pipeline_view, diag_text=diag_text
                )
        except Exception:
            pass

        return res

    ctx.on("tools/post-execute", _post_execute_diagnostics)

    # 2. Active tools registration
    tools_svc = getattr(ctx, "tools", None)
    if tools_svc is not None and hasattr(tools_svc, "register"):

        async def _lsp_definition(args: dict[str, Any]) -> str:
            p = Path(str(args.get("path", "")))
            if not p.is_absolute():
                p = root / p
            line = int(args.get("line", 0))
            char = int(args.get("character", 0))
            return await service.get_definition(p, line, char)

        async def _lsp_references(args: dict[str, Any]) -> str:
            p = Path(str(args.get("path", "")))
            if not p.is_absolute():
                p = root / p
            line = int(args.get("line", 0))
            char = int(args.get("character", 0))
            return await service.get_references(p, line, char)

        tools_svc.register(
            define_tool(
                name="lsp_definition",
                description="Find symbol definition location using LSP.",
                parameters={
                    "path": {
                        "type": "string",
                        "description": "Target file path.",
                        "required": True,
                    },
                    "line": {
                        "type": "integer",
                        "description": "Zero-indexed line number.",
                        "required": True,
                    },
                    "character": {
                        "type": "integer",
                        "description": "Zero-indexed column character.",
                        "required": True,
                    },
                },
                execute=_lsp_definition,
            )
        )

        tools_svc.register(
            define_tool(
                name="lsp_references",
                description="Find all references to symbol at location via LSP.",
                parameters={
                    "path": {
                        "type": "string",
                        "description": "Target file path.",
                        "required": True,
                    },
                    "line": {
                        "type": "integer",
                        "description": "Zero-indexed line number.",
                        "required": True,
                    },
                    "character": {
                        "type": "integer",
                        "description": "Zero-indexed column character.",
                        "required": True,
                    },
                },
                execute=_lsp_references,
            )
        )

    return service


apply.inject = ["tools"]  # type: ignore[attr-defined]
