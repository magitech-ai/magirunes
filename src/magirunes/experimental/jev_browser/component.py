"""Animas service and ``jev_browser`` tool over ``ctx.jev`` and ``ctx.llm``."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any, ClassVar

from animas import Context, Service
from magimoire.tools.schema import ToolArgsError, define_tool

from magirunes.experimental.jev_browser.action_core import (
    DEFAULT_MAX_STEPS,
    ActionDriver,
    JevActionLoop,
)
from magirunes.experimental.jev_browser.playwright_driver import (
    PlaywrightBrowserDriver,
    validate_browser_url,
)

DriverFactory = Callable[[str, Mapping[str, Any]], ActionDriver]


def _default_driver_factory(url: str, options: Mapping[str, Any]) -> ActionDriver:
    return PlaywrightBrowserDriver(
        url,
        headless=bool(options.get("headless", True)),
        allowed_schemes=tuple(options.get("allowed_schemes", ("http", "https"))),
    )


class JevBrowserService(Service):
    """``ctx.jevBrowser``: Jev System-1 browser task runner."""

    inject: ClassVar[list[str]] = ["jev"]

    def __init__(
        self,
        ctx: Context,
        config: Mapping[str, Any] | None = None,
        *,
        driver_factory: DriverFactory | None = None,
    ) -> None:
        super().__init__(ctx, "jevBrowser")
        cfg = dict(config or {})
        self.default_max_steps = int(cfg.get("max_steps", DEFAULT_MAX_STEPS))
        self.text_model: str | None = (
            str(cfg["text_model"]) if cfg.get("text_model") else None
        )
        self.headless = bool(cfg.get("headless", True))
        self.allowed_schemes = tuple(cfg.get("allowed_schemes", ("http", "https")))
        factory_from_cfg = cfg.get("driver_factory")
        self._driver_factory: DriverFactory = (
            driver_factory
            or (factory_from_cfg if callable(factory_from_cfg) else None)
            or _default_driver_factory
        )

    async def run_goal(
        self,
        url: str,
        goal: str,
        *,
        max_steps: int | None = None,
        text_model: str | None = None,
        headless: bool | None = None,
        session: Any | None = None,
    ) -> dict[str, Any]:
        """Navigate to *url* and drive *goal* via Jev System-1 choices."""
        validated_url = validate_browser_url(url, allowed_schemes=self.allowed_schemes)
        steps = self.default_max_steps if max_steps is None else max_steps
        if isinstance(steps, bool) or not isinstance(steps, int) or steps <= 0:
            raise ValueError("max_steps must be a positive integer")
        jev = self.ctx.get("jev", None, strict=False)
        if jev is None:
            raise RuntimeError("jev-browser requires ctx.jev (jev-service)")
        llm = self.ctx.get("llm", None, strict=False)
        driver = self._driver_factory(
            validated_url,
            {
                "headless": self.headless if headless is None else headless,
                "allowed_schemes": self.allowed_schemes,
            },
        )
        loop = JevActionLoop(
            driver,
            jev,
            goal,
            llm=llm,
            text_model=text_model or self.text_model,
            session=session,
            max_steps=steps,
        )
        snap: dict[str, Any] = {}
        try:
            async for step_snap in loop.run():
                snap = step_snap
            if not snap:  # pragma: no cover - defensive when loop stopped immediately
                snap = loop.snapshot()
        finally:
            await loop.close()

        page = snap.get("page") or {}
        return {
            "status": snap.get("status", "blocked"),
            "url": page.get("url", validated_url),
            "title": page.get("title", ""),
            "text": page.get("text", ""),
            "steps": len(snap.get("history", ())),
            "history": list(snap.get("history", ())),
            "elapsed_ms": snap.get("elapsed_ms", 0),
        }


def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> list[Any]:
    """Mount ``ctx.jevBrowser`` and register the ``jev_browser`` tool."""
    tools = ctx.get("tools", None, strict=False)
    if tools is None:
        raise RuntimeError("jev-browser requires the tools service")
    if ctx.get("jev", None, strict=False) is None:
        raise RuntimeError("jev-browser requires the jev service")

    cfg = {**(config or {}), **kwargs}
    service = JevBrowserService(ctx, cfg)

    async def _handle_jev_browser(
        args: dict[str, Any], exec_view: Any = None
    ) -> dict[str, Any]:
        signal = exec_view.get("signal") if isinstance(exec_view, Mapping) else None
        if signal is not None and getattr(signal, "aborted", False):
            signal.throw_if_aborted()
        url = args.get("url")
        goal = args.get("goal")
        if not isinstance(url, str) or not url.strip():
            raise ToolArgsError(["url must be a non-empty string"])
        if not isinstance(goal, str) or not goal.strip():
            raise ToolArgsError(["goal must be a non-empty string"])
        max_steps = args.get("max_steps")
        if max_steps is not None and (
            isinstance(max_steps, bool)
            or not isinstance(max_steps, int)
            or max_steps <= 0
        ):
            raise ToolArgsError(["max_steps must be a positive integer"])
        text_model = args.get("text_model")
        headless = args.get("headless")
        session = None
        if isinstance(exec_view, Mapping):
            session = exec_view.get("session") or getattr(
                exec_view.get("agent"), "session", None
            )
        return await service.run_goal(
            url,
            goal,
            max_steps=max_steps,
            text_model=str(text_model)
            if isinstance(text_model, str) and text_model
            else None,
            headless=bool(headless) if isinstance(headless, bool) else None,
            session=session,
        )

    disposer = tools.register(
        define_tool(
            name="jev_browser",
            description=(
                "Automate a web page toward a goal using Jev System-1 structured "
                "DOM/accessibility action selection (Playwright/CDP, no screenshots)."
            ),
            parameters={
                "url": {
                    "type": "string",
                    "required": True,
                    "description": "Target http(s) URL to open.",
                },
                "goal": {
                    "type": "string",
                    "required": True,
                    "description": "Task objective to achieve on the page.",
                },
                "max_steps": {
                    "type": "integer",
                    "description": "Maximum action budget (default 60).",
                },
                "text_model": {
                    "type": "string",
                    "description": (
                        "Optional small LLM model slug for TYPE_TEXT fields."
                    ),
                },
                "headless": {
                    "type": "boolean",
                    "description": "Launch Chromium headless (default true).",
                },
            },
            output={
                "schema": {"type": "object", "additionalProperties": True},
                "render": lambda _args, value: [
                    {"type": "text", "text": json.dumps(value, default=str)}
                ],
            },
            execute=_handle_jev_browser,
        )
    )
    return [disposer]


apply.inject = ["jev", "tools"]  # type: ignore[attr-defined]

__all__ = ["DriverFactory", "JevBrowserService", "apply"]
