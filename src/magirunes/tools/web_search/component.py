"""Animas component entry point for the keyless web search provider.

Registers a ``WebSearchProvider`` on ``ctx.web`` so ``magimoire``'s built-in
``web_search`` tool routes through SearXNG (when ``SEARXNG_URL`` is set) or
DuckDuckGo without colliding with ``base.yaml``'s ``tool-web``.
"""

from __future__ import annotations

import asyncio
from typing import Any

from animas import Context

from magirunes.tools.web_search.handlers import MAX_RESULTS, handle_web_search


class KeylessWebSearchProvider:
    """``WebSearchProvider`` backed by SearXNG (when configured) or DuckDuckGo."""

    id = "keyless-web-search"
    title: str | None = "Keyless Web Search (SearXNG / DuckDuckGo)"
    description: str | None = (
        "Keyless web search via SEARXNG_URL when configured, otherwise DuckDuckGo."
    )

    def __init__(self, max_results: int = MAX_RESULTS) -> None:
        self.max_results = max_results

    def available(self) -> bool:
        return True

    async def ready(self, llm_provider: str | None) -> bool:
        del llm_provider
        return True

    async def search(
        self, request: dict[str, Any], signal: Any = None
    ) -> dict[str, Any]:
        if signal is not None:
            signal.throw_if_aborted()
        query = str(request.get("query", "")).strip()
        if not query:
            return {"content": "", "sources": [], "truncated": False}
        raw = await asyncio.to_thread(handle_web_search, {"query": query})
        sources: list[dict[str, str]] = []
        for line in raw.splitlines():
            if ": http" in line:
                title, url = line.split(": http", 1)
                sources.append({"title": title.strip(), "url": f"http{url.strip()}"})
        return {
            "content": raw,
            "sources": sources[: self.max_results],
            "truncated": len(sources) > self.max_results,
        }


def apply(ctx: Context, config: dict[str, Any] | None = None, **kwargs: Any) -> Any:
    """Register the keyless search provider on ``ctx.web``."""
    cfg = {**(config or {}), **kwargs}
    max_results = int(cfg.get("max_results", MAX_RESULTS))
    provider = KeylessWebSearchProvider(max_results=max_results)
    disposer = ctx.web.register_search_provider(provider)
    ctx.effect(lambda: disposer, label="web-search-tool: unregister")
    return disposer


apply.inject = ["web"]  # type: ignore[attr-defined]
