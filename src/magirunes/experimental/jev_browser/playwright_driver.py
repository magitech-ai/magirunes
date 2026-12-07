"""Playwright/CDP accessibility/DOM driver for ``jev_browser``.

Replaces ``browser-harness`` CLI subprocesses with Playwright async Page/CDP
control while keeping ``jev-ultrafast``'s exact DOM snapshot, node identity
cache, semantic freshness checks, geometry checks, and ``elementFromPoint``
occlusion checks (no screenshot or VLM loops).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from magirunes.experimental.jev_browser.action_core import (
    StalePageError,
    compute_fingerprint,
)

READ_STATE_JS = Path(__file__).with_name("snapshot.js").read_text(encoding="utf-8")
MARKER_JS = (
    f"(() => {{ const state={READ_STATE_JS}; return state?.marker ?? null; }})()"
)

DEFAULT_ALLOWED_SCHEMES = frozenset({"http", "https"})

_AFTER_INPUT_JS = """(action => new Promise(resolve => {
  const field = window.__jevFast?.nodes.get(action.node);
  const autocomplete =
    action.kind === 'fill' && field?.getAttribute('role') === 'combobox';
  let frames = 0, stopped = false;
  const finish = () => { stopped = true; resolve(null); };
  setTimeout(finish, autocomplete ? 200 : 50);
  const ready = () => {
    if (stopped) return;
    const ids = (
      field?.getAttribute('aria-controls') ||
      field?.getAttribute('aria-owns') || ''
    ).split(/\\s+/).filter(Boolean);
    const roots = ids.length
      ? ids.map(id => document.getElementById(id)).filter(Boolean)
      : [document];
    const options = roots.flatMap(
      root => [...root.querySelectorAll('[role="option"]')]
    );
    if (++frames >= 2 && (!autocomplete || options.some(e => {
      const r = e.getBoundingClientRect();
      return r.width && r.height && r.bottom > 0 && r.top < innerHeight &&
        e.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
    }))) finish();
    else requestAnimationFrame(ready);
  };
  requestAnimationFrame(ready);
}))("""

_CHECK_AND_SELECT_JS = """(action => {
  const e = window.__jevFast?.nodes.get(action.node);
  if (!e?.isConnected || e.matches(':disabled') ||
      e.closest('[aria-disabled="true"],[inert]') ||
      !e.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) {
    return null;
  }
  if (action.kind === 'fill' &&
      (e.readOnly || e.getAttribute('aria-readonly') === 'true')) {
    return null;
  }
  const r = e.getBoundingClientRect();
  const x = r.x + r.width / 2, y = r.y + r.height / 2;
  if (!r.width || !r.height || x < 0 || y < 0 ||
      x >= innerWidth || y >= innerHeight) {
    return null;
  }
  if (!e.contains(document.elementFromPoint(x, y))) return null;
  if (action.kind === 'select') {
    if (e.tagName !== 'SELECT' || ![...e.options].some(
        o => o.value === action.value && !o.disabled &&
             !o.closest('optgroup[disabled]'))) {
      return null;
    }
    e.value = action.value;
    e.dispatchEvent(new Event('input', {bubbles: true}));
    e.dispatchEvent(new Event('change', {bubbles: true}));
  }
  return {x, y};
})("""


def validate_browser_url(
    url: str,
    *,
    allowed_schemes: Sequence[str] = ("http", "https"),
) -> str:
    """Validate and normalize a navigation URL (fail-closed scheme check)."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("jev_browser: url must be a non-empty string")
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    schemes = {s.lower() for s in allowed_schemes}
    if not parsed.scheme or parsed.scheme.lower() not in schemes:
        raise ValueError(
            f"jev_browser: unsupported URL scheme {parsed.scheme!r}; "
            f"allowed: {sorted(schemes)}"
        )
    if parsed.scheme.lower() in {"http", "https"} and not parsed.netloc:
        raise ValueError("jev_browser: http(s) URL requires a host")
    return cleaned


def _load_playwright_async() -> Any:
    try:
        return importlib.import_module("playwright.async_api")
    except ImportError as exc:
        raise RuntimeError(
            "jev_browser requires the optional `playwright` package; install "
            "with `uv add magirunes[browser]` or enable `jev-browser` via "
            "PluginManager."
        ) from exc


class PlaywrightBrowserDriver:
    """Playwright/CDP :class:`ActionDriver` with deterministic DOM/occlusion checks."""

    def __init__(
        self,
        url: str,
        *,
        page: Any | None = None,
        cdp_session: Any | None = None,
        headless: bool = True,
        viewport_width: int = 1120,
        viewport_height: int = 780,
        allowed_schemes: Sequence[str] = ("http", "https"),
        playwright_loader: Callable[[], Any] | None = None,
    ) -> None:
        self.url = validate_browser_url(url, allowed_schemes=allowed_schemes)
        self._page = page
        self._cdp = cdp_session
        self._owns_browser = page is None
        self._headless = headless
        self._viewport_width = viewport_width
        self._viewport_height = viewport_height
        self._playwright_loader = playwright_loader or _load_playwright_async
        self._pw_cm: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._after_input: Mapping[str, Any] | None = None
        self._opened = False

    async def ensure_open(self) -> None:
        """Open Playwright browser/page (or navigate injected page) once."""
        if self._opened:
            return
        if self._page is None:
            pw_mod = self._playwright_loader()
            self._pw_cm = pw_mod.async_playwright()
            pw = await self._pw_cm.__aenter__()
            self._browser = await pw.chromium.launch(headless=self._headless)
            self._context = await self._browser.new_context(
                viewport={
                    "width": self._viewport_width,
                    "height": self._viewport_height,
                }
            )
            self._page = await self._context.new_page()
            self._cdp = await self._context.new_cdp_session(self._page)
        await self._page.goto(self.url, wait_until="domcontentloaded")
        self._opened = True

    async def _evaluate(self, expression: str) -> Any:
        assert self._page is not None
        try:
            return await self._page.evaluate(expression)
        except Exception as exc:
            raise StalePageError(f"Document changed during evaluation: {exc}") from exc

    async def observe(self) -> dict[str, Any]:
        await self.ensure_open()
        if self._after_input is not None:
            prev_action = dict(self._after_input)
            self._after_input = None
            try:
                await self._evaluate(_AFTER_INPUT_JS + json.dumps(prev_action) + ")")
            except StalePageError:
                pass

        for attempt in range(10):
            try:
                info = await self._evaluate(READ_STATE_JS)
                if not isinstance(info, dict):
                    raise StalePageError("Document is navigating")
                info["fingerprint"] = compute_fingerprint(info)
                return info
            except StalePageError:
                if attempt == 9:
                    raise
                await asyncio.sleep(0.02)
        raise StalePageError("Page did not settle")  # pragma: no cover

    async def fresh(
        self, page: Mapping[str, Any], action: Mapping[str, Any] | None = None
    ) -> bool:
        await self.ensure_open()
        if action is not None and action.get("kind") in {"click", "select"}:
            node = action.get("node")
            if type(node) is not int:
                return False
            current: list[Any] | None = await self._evaluate(
                "(() => { const c = window.__jevFast; "
                f"return c ? [c.pageKey(), c.guard(c.nodes.get({node}))] : null; }})()"
            )
            guards = page.get("guards") or {}
            return current == [page.get("page_key"), guards.get(str(node))]
        marker: str | None = await self._evaluate(MARKER_JS)
        return marker == page.get("marker")

    async def _dispatch_scroll(self, delta: float) -> None:
        if self._cdp is not None:
            await self._cdp.send(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseWheel",
                    "x": self._viewport_width / 2,
                    "y": self._viewport_height - 130,
                    "deltaX": 0,
                    "deltaY": delta,
                },
            )
        else:
            assert self._page is not None
            await self._page.mouse.wheel(0, delta)

    async def _resolve_target(self, action: Mapping[str, Any]) -> dict[str, Any]:
        node = action.get("node")
        if type(node) is not int:
            raise ValueError("Invalid observed node")
        target = await self._evaluate(
            _CHECK_AND_SELECT_JS + json.dumps(dict(action)) + ")"
        )
        if target is None:
            if action.get("kind") == "select":
                raise RuntimeError(
                    "Dropdown execution was not confirmed; inspect before retrying."
                )
            raise StalePageError("Target changed or is covered. Observe again.")
        return dict(target)

    async def _dispatch_pointer_and_text(
        self, kind: str, x: float, y: float, text: str | None
    ) -> None:
        if kind == "fill" and (text is None or not text.strip()):
            raise ValueError("TYPE_TEXT requires non-empty text")
        if self._cdp is not None:
            for event_type in ("mousePressed", "mouseReleased"):
                await self._cdp.send(
                    "Input.dispatchMouseEvent",
                    {
                        "type": event_type,
                        "x": x,
                        "y": y,
                        "button": "left",
                        "clickCount": 1,
                    },
                )
            if kind == "fill":
                assert text is not None
                mod = 4 if sys.platform == "darwin" else 2
                for key_ev in ("keyDown", "keyUp"):
                    await self._cdp.send(
                        "Input.dispatchKeyEvent",
                        {
                            "type": key_ev,
                            "key": "a",
                            "code": "KeyA",
                            "modifiers": mod,
                            **(
                                {"commands": ["selectAll"]}
                                if key_ev == "keyDown"
                                else {}
                            ),
                        },
                    )
                await self._cdp.send("Input.insertText", {"text": text})
            return
        assert self._page is not None
        await self._page.mouse.click(x, y)
        if kind == "fill":
            assert text is not None
            select_all = "Meta+a" if sys.platform == "darwin" else "Control+a"
            await self._page.keyboard.press(select_all)
            await self._page.keyboard.insert_text(text)

    async def act(
        self,
        action: Mapping[str, Any],
        page: Mapping[str, Any],
        *,
        text: str | None = None,
    ) -> dict[str, Any]:
        await self.ensure_open()
        if not await self.fresh(page, action):
            raise StalePageError("Page changed since this decision. Observe again.")

        kind = str(action.get("kind", ""))
        if kind == "wait":
            await asyncio.sleep(0.1)
            return {"executed": action.get("id")}

        if kind == "scroll":
            await self._dispatch_scroll(float(action.get("delta", 0)))
            self._after_input = dict(action)
            return {"executed": action.get("id")}

        target = await self._resolve_target(action)
        if kind != "select":
            await self._dispatch_pointer_and_text(
                kind, float(target["x"]), float(target["y"]), text
            )

        self._after_input = dict(action)
        return {"executed": action.get("id")}

    async def close(self) -> None:
        if self._owns_browser:
            if self._context is not None:
                await self._context.close()
                self._context = None
            if self._browser is not None:
                await self._browser.close()
                self._browser = None
            if self._pw_cm is not None:
                await self._pw_cm.__aexit__(None, None, None)
                self._pw_cm = None
        self._opened = False


__all__ = [
    "DEFAULT_ALLOWED_SCHEMES",
    "MARKER_JS",
    "READ_STATE_JS",
    "PlaywrightBrowserDriver",
    "validate_browser_url",
]
