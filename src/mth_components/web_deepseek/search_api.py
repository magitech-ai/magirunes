# ruff: noqa: E501, RUF001
"""DeepSeek Search API provider: one direct request per search.

Ports ``packages/web/web-deepseek-api/src/search.ts`` from the pinned dsh
reference. No auxiliary model request is made; the endpoint returns the
sources directly.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, cast

from mth_components.web_deepseek.transport import (
    DeepSeekWebAuth,
    DeepSeekWebGuidance,
    WebRequest,
    default_http_post,
    dispatch_deepseek_web,
    has_deepseek_web_credential,
    invalid_response,
    is_deepseek_web_auth_ready,
    is_record,
    search_aborted,
)

DEEPSEEK_SEARCH_API_PROVIDER_ID = "deepseek-search-api"
DEEPSEEK_WEB_API_BASE_URL = "https://api.deepseek.com/v1/tools"
DEEPSEEK_DEFAULT_COUNT = 10
DEEPSEEK_SEARCH_REQUESTS_PER_SECOND = 5
ORIGINAL_QUESTION_MAX_CHARS = 128

DESCRIPTION: dict[str, str] = {
    "en": "Incurs charges, paid by the account or API key chosen under Billing.",
    "zh": "会产生费用，由「计费方式」选定的账号或 API Key 支付。",
    "ja": "料金が発生し、「課金方法」で選んだアカウントまたは API キーに請求されます。",
    "es": "Genera cargos, que paga la cuenta o la clave de API elegida en Facturación.",
    "fr": "Entraîne des frais, payés par le compte ou la clé API choisi dans Facturation.",
    "de": "Verursacht Kosten, die das unter Abrechnung gewählte Konto oder der API-Schlüssel trägt.",
    "ru": "Услуга платная: оплата идёт с аккаунта или ключа API, выбранного в разделе «Оплата».",
    "pt": "Gera cobranças, pagas pela conta ou chave de API escolhida em Cobrança.",
}


def map_search_response(response: Any) -> dict[str, Any]:
    """Validate the Search API response and project its sources."""
    if not is_record(response) or not isinstance(response.get("results"), list):
        raise invalid_response()
    sources: list[dict[str, str]] = []
    for item in response["results"]:
        if not is_record(item):
            raise invalid_response()
        url = item.get("url")
        title = item.get("title")
        snippet = item.get("snippet")
        summary = item.get("summary", None)
        date = item.get("date", _MISSING)
        if (
            not isinstance(url, str)
            or not url
            or not isinstance(title, str)
            or not isinstance(snippet, str)
            or (summary is not None and not isinstance(summary, str))
            or (date is not None and not isinstance(date, str))
        ):
            raise invalid_response()
        source: dict[str, str] = {"url": url}
        if title:
            source["title"] = title
        if snippet:
            source["snippet"] = snippet
        if isinstance(summary, str) and summary:
            source["summary"] = summary
        if isinstance(date, str) and date:
            source["publishedAt"] = date
        sources.append(source)
    return {"sources": sources, "truncated": False}


_MISSING = object()


def bounded_question(question: str | None) -> str | None:
    """Collapse whitespace and keep the first 128 characters for ``ori_question``."""
    collapsed = re.sub(r"\s+", " ", question).strip() if question else ""
    if not collapsed:
        return None
    return collapsed[:ORIGINAL_QUESTION_MAX_CHARS]


def _positive_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


class DeepSeekSearchApiProvider:
    """Search provider over the DeepSeek Search API."""

    id = DEEPSEEK_SEARCH_API_PROVIDER_ID
    description = DESCRIPTION
    title: str | None = None

    def __init__(
        self,
        resolve_options: Callable[[], dict[str, Any]],
        *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._resolve_options = resolve_options
        self._clock = clock or (lambda: time.monotonic() * 1000)
        self._sleep = sleep or asyncio.sleep
        self._starts: list[float] = []

    def available(self) -> bool:
        """Whether a credential and valid limits can serve a search."""
        options = self._resolve_options()
        return (
            has_deepseek_web_credential(options["auth"])
            and _positive_integer(options["count"])
            and _positive_integer(options["requestsPerSecond"])
        )

    async def ready(self, llm_provider: str | None = None) -> bool:
        """Whether the next search would find a credential; no request is sent."""
        return await is_deepseek_web_auth_ready(self._resolve_options()["auth"])

    async def _wait_for_slot(self, limit: int, signal: Any) -> None:
        """Wait until fewer than ``limit`` requests started in the last second."""
        while True:
            if signal is not None and getattr(signal, "aborted", False):
                raise search_aborted(signal)
            now = self._clock()
            while self._starts and self._starts[0] < now - 1000:
                self._starts.pop(0)
            if not self._starts or len(self._starts) < limit:
                self._starts.append(now)
                return
            delay = (self._starts[0] + 1001 - now) / 1000
            await self._abortable_delay(delay, signal)

    async def _abortable_delay(self, seconds: float, signal: Any) -> None:
        if signal is None:
            await self._sleep(seconds)
            return
        delaying = asyncio.ensure_future(self._sleep(seconds))
        waiter = asyncio.ensure_future(self._abort_wait(signal))
        try:
            done, _ = await asyncio.wait(
                {delaying, waiter}, return_when=asyncio.FIRST_COMPLETED
            )
            if waiter in done and delaying not in done:
                delaying.cancel()
                try:
                    await delaying
                except BaseException:
                    pass
                raise search_aborted(signal)
        finally:
            waiter.cancel()
            try:
                await waiter
            except BaseException:
                pass

    @staticmethod
    async def _abort_wait(signal: Any) -> None:
        event = asyncio.Event()
        remove = signal.on_abort(event.set)
        try:
            if not signal.aborted:
                await event.wait()
        finally:
            remove()

    async def search(
        self, request: dict[str, Any], signal: Any = None
    ) -> dict[str, Any]:
        """Run one direct search with a single settings and credential snapshot."""
        options = self._resolve_options()
        question = bounded_question(
            (options.get("originalQuestion") or (lambda: None))()
        )
        count = options["count"]
        body: dict[str, Any] = {
            "query": request["query"],
            "count": min(count, request.get("maxResults", count)),
            "need_content": False,
        }
        if question is not None:
            body["ori_question"] = question
        auth: DeepSeekWebAuth = options["auth"]
        guidance: DeepSeekWebGuidance = options["guidance"]
        return cast(
            "dict[str, Any]",
            await dispatch_deepseek_web(
                auth,
                WebRequest(
                    body=body,
                    decode=map_search_response,
                    guidance=guidance,
                    http_post=options.get("http_post") or default_http_post,
                    wait_to_send=lambda s: self._wait_for_slot(
                        options["requestsPerSecond"], s
                    ),
                ),
                signal,
            ),
        )


__all__ = [
    "DEEPSEEK_DEFAULT_COUNT",
    "DEEPSEEK_SEARCH_API_PROVIDER_ID",
    "DEEPSEEK_SEARCH_REQUESTS_PER_SECOND",
    "DEEPSEEK_WEB_API_BASE_URL",
    "DESCRIPTION",
    "DeepSeekSearchApiProvider",
    "bounded_question",
    "map_search_response",
]
