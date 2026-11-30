# ruff: noqa: E501, RUF001, PLR0912, PLR0915
"""DeepSeek native server-side search over the Anthropic Messages API.

Ports ``packages/web/web-search-deepseek/src/provider.ts`` from the pinned dsh
reference. Each search spends one model turn with the ``web_search_20250305``
server tool; missing result blocks are an error, never prose scraping.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from magitech_harness.web import WebError

from mth_components.web_deepseek.transport import (
    REDIRECT_STATUSES,
    USER_AGENT,
    HttpPost,
    compose_signal,
    default_http_post,
    web_error,
)

DEEPSEEK_PROVIDER_ID = "deepseek-official"
DEEPSEEK_DEFAULT_BASE_URL = "https://api.deepseek.com/anthropic/v1"
DEEPSEEK_DEFAULT_MODEL = "deepseek-v4-flash"
DEEPSEEK_DEFAULT_API_VERSION = "2023-06-01"
DEEPSEEK_DEFAULT_MAX_TOKENS = 4096
DEEPSEEK_DEFAULT_MAX_USES = 5

DESCRIPTION: dict[str, str] = {
    "en": "No per-search charge, but every search uses extra model tokens. Requires a DeepSeek account or API key.",
    "zh": "搜索不按次收费，每次搜索都会额外消耗模型 token。需要 DeepSeek 账号或 API Key。",
    "ja": "検索ごとの料金はかかりませんが、検索のたびに追加のモデルトークンを消費します。DeepSeek アカウントまたは API キーが必要です。",
    "es": "Sin cargo por búsqueda, pero cada búsqueda consume tokens adicionales del modelo. Requiere una cuenta de DeepSeek o una clave de API.",
    "fr": "Sans frais par recherche, mais chaque recherche consomme des jetons de modèle supplémentaires. Nécessite un compte DeepSeek ou une clé API.",
    "de": "Keine Kosten pro Suche, aber jede Suche verbraucht zusätzliche Modell-Tokens. Erfordert ein DeepSeek-Konto oder einen API-Schlüssel.",
    "ru": "Плата за каждый поиск не взимается, но каждый поиск расходует дополнительные токены модели. Требуется учётная запись DeepSeek или ключ API.",
    "pt": "Sem cobrança por pesquisa, mas cada pesquisa consome tokens extras do modelo. Requer uma conta DeepSeek ou uma chave de API.",
}


def citation_snippets(blocks: list[dict[str, Any]]) -> dict[str, str]:
    """Build a URL to cited-text map from every text block's citations."""
    result: dict[str, str] = {}
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        for citation in block.get("citations") or []:
            if not isinstance(citation, dict):
                continue
            url = citation.get("url")
            text = citation.get("cited_text")
            if url and text and url not in result:
                result[url] = text
    return result


def map_anthropic_response(response: dict[str, Any]) -> dict[str, Any]:
    """Map an Anthropic Messages response to a normalized search result."""
    blocks = response.get("content") or []
    result_blocks = [
        b
        for b in blocks
        if isinstance(b, dict) and b.get("type") == "web_search_tool_result"
    ]
    if not result_blocks:
        raise WebError(
            "DeepSeek returned no web_search_tool_result blocks; the request may not have triggered native web search",
            "WEB_PROVIDER_ERROR",
        )
    snippets = citation_snippets(blocks)
    seen: set[str] = set()
    sources: list[dict[str, str]] = []
    for block in result_blocks:
        for item in block.get("content") or []:
            if not isinstance(item, dict) or item.get("type") != "web_search_result":
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url or url in seen:
                continue
            seen.add(url)
            snippet = item.get("snippet")
            if not snippet:
                snippet = snippets.get(url)
            source: dict[str, str] = {"url": url}
            if item.get("title"):
                source["title"] = item["title"]
            if snippet:
                source["snippet"] = snippet
            if item.get("page_age"):
                source["publishedAt"] = item["page_age"]
            sources.append(source)
    return {"sources": sources, "truncated": False}


def _aborted(signal: Any) -> bool:
    return bool(signal is not None and getattr(signal, "aborted", False))


def _search_aborted(signal: Any = None, fallback: Any = None) -> WebError:
    reason = getattr(signal, "reason", None) if _aborted(signal) else fallback
    return web_error("DeepSeek search aborted", "WEB_ABORTED", reason)


def _endpoint_error(endpoint: str, message: str, cause: Any = None) -> WebError:
    return web_error(
        message
        + f"\n\nThe web request used endpoint {json.dumps(endpoint)}. Search endpoint configuration is separate from chat. "
        "If that endpoint is not intended, guide the user to Plugins > Built-in plugin settings > Web search and fetch, "
        "select DeepSeek server-side search under Search, and change and save its Base URL. If that settings page is "
        "unavailable, the user can set web-search-deepseek.baseURL to a trusted DeepSeek endpoint. "
        "Only the user should choose or change the endpoint.",
        "WEB_PROVIDER_ERROR",
        cause,
    )


def _signed_out(cause: Any) -> WebError:
    return web_error(
        "The DeepSeek account signed out before this web search finished. Guide the user to sign in to DeepSeek again; "
        "the search endpoint does not need changing.",
        "WEB_PROVIDER_ERROR",
        cause,
    )


def _account_rejected(message: str) -> WebError:
    return WebError(
        message + "\n\nDeepSeek rejected the account sign-in used for this web search. "
        "Guide the user to sign in to DeepSeek again; the search endpoint does not need changing.",
        "WEB_PROVIDER_ERROR",
    )


def _dispatchable(base_url: str) -> bool:
    try:
        parsed = urlparse(base_url)
    except ValueError:
        return False
    return bool(
        parsed.scheme and parsed.netloc and not parsed.username and not parsed.password
    )


def _positive_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


class DeepSeekSearchProvider:
    """Native DeepSeek search provider."""

    id = DEEPSEEK_PROVIDER_ID
    description = DESCRIPTION
    title: str | None = None

    def __init__(self, resolve_options: Callable[[], dict[str, Any]]) -> None:
        self._resolve_options = resolve_options

    def available(self) -> bool:
        """Whether a credential and valid limits can serve a search."""
        options = self._resolve_options()
        return (
            (bool(options.get("apiKey")) or options.get("authorize") is not None)
            and _dispatchable(options["baseURL"])
            and _positive_integer(options["maxTokens"])
            and _positive_integer(options["maxUses"])
        )

    async def ready(self, llm_provider: str | None = None) -> bool:
        """Whether the next search would have a credential; nothing is sent."""
        options = self._resolve_options()
        if options.get("authorize") is not None:
            return True
        return bool(options.get("apiKey"))

    async def _auth_headers(
        self,
        options: dict[str, Any],
        endpoint: str,
        signal: Any,
    ) -> dict[str, Any]:
        authorize = options.get("authorize")
        released = None
        if authorize is not None:
            if _aborted(signal):
                raise _search_aborted(signal)
            try:
                released = await authorize(endpoint, signal)
            except WebError as error:
                if error.code == "WEB_ABORTED":
                    raise
                raise WebError(
                    f"DeepSeek search credential resolution failed: {error}",
                    "WEB_PROVIDER_ERROR",
                ) from error
            except Exception as error:
                raise WebError(
                    f"DeepSeek search credential resolution failed: {error}",
                    "WEB_PROVIDER_ERROR",
                ) from error
        if released is not None:
            return {
                "kind": getattr(released, "kind", "account"),
                "headers": getattr(released, "headers", {}),
                "revoked": getattr(released, "revoked", None),
                "reject": getattr(released, "reject", None),
            }
        if _aborted(signal):
            raise _search_aborted(signal)
        api_key = options.get("apiKey")
        if api_key:
            return {
                "kind": "api-key",
                "headers": {"x-api-key": api_key, "authorization": f"Bearer {api_key}"},
                "revoked": None,
                "reject": None,
            }
        ref = options.get("apiKeyEnv", "DEEPSEEK_API_KEY")
        raise WebError(
            f'DeepSeek search has no API key for "{ref}"; store it through the credentials service '
            "(the web Models page writes it), export it in the launching environment, or set a literal "
            '"apiKey" in the web-search-deepseek config; a conversation using a DeepSeek Account model '
            "searches with the account sign-in instead",
            "WEB_PROVIDER_CREDENTIAL_MISSING",
        )

    async def search(
        self, request: dict[str, Any], signal: Any = None
    ) -> dict[str, Any]:
        """Run one native search with a single options snapshot."""
        options = self._resolve_options()
        endpoint = f"{options['baseURL']}/messages"
        auth = await self._auth_headers(options, endpoint, signal)
        if _aborted(signal):
            raise _search_aborted(signal)
        body: dict[str, Any] = {
            "model": options["model"],
            "max_tokens": options["maxTokens"],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": f"Perform a web search for the query: {request['query']}",
                        }
                    ],
                }
            ],
            "tools": [
                {
                    "type": "web_search_20250305",
                    "name": "web_search",
                    "max_uses": options["maxUses"],
                }
            ],
            "thinking": {"type": "disabled"},
        }
        record = options.get("recordRequest")
        if record is not None:
            record(
                {
                    "endpoint": endpoint,
                    "apiVersion": options["apiVersion"],
                    "body": body,
                }
            )
        if _aborted(signal):
            raise _search_aborted(signal)

        def interrupted(error: BaseException) -> WebError | None:
            if _aborted(signal):
                return _search_aborted(signal, error)
            revoked = auth.get("revoked")
            if revoked is not None and getattr(revoked, "aborted", False):
                return _signed_out(error)
            if isinstance(error, asyncio.CancelledError):
                return _search_aborted(signal, error)
            return None

        headers = {
            **auth["headers"],
            "anthropic-version": options["apiVersion"],
            "content-type": "application/json",
            "accept": "application/json",
            "user-agent": USER_AGENT,
        }
        post: HttpPost = options.get("http_post") or default_http_post
        live = compose_signal(signal, auth.get("revoked"))
        try:
            response = await post(endpoint, headers, json.dumps(body), live)
        except WebError:
            raise
        except (Exception, asyncio.CancelledError) as error:
            stopped = interrupted(error)
            if stopped is not None:
                raise stopped from error
            raise _endpoint_error(
                endpoint, f"DeepSeek search request failed: {error}", error
            ) from error
        if response.status_code in REDIRECT_STATUSES:
            raise _endpoint_error(
                endpoint,
                f"DeepSeek search request failed: redirect ({response.status_code})",
            )

        if not 200 <= response.status_code < 300:
            status = response.status_code
            message = f"DeepSeek API error (HTTP {status})"
            aborted: WebError | None = None
            try:
                parsed = response.json()
                detail: Any = None
                if isinstance(parsed, dict):
                    raw = parsed.get("error")
                    if isinstance(raw, str):
                        detail = raw
                    elif isinstance(raw, dict):
                        detail = raw.get("message")
                    if detail is None:
                        detail = parsed.get("message")
                if isinstance(detail, str) and detail:
                    message += f": {detail}"
            except Exception as error:
                aborted = interrupted(error)
            if status == 401 and auth.get("kind") == "account":
                reject = auth.get("reject")
                if reject is not None:
                    try:
                        await reject()
                    except Exception:
                        pass
                raise aborted or _account_rejected(message)
            if aborted is not None:
                raise aborted
            raise _endpoint_error(endpoint, message)

        try:
            payload = response.json()
            if _aborted(signal):
                raise _search_aborted(signal)
            return map_anthropic_response(payload)
        except WebError as error:
            stopped = interrupted(error)
            if stopped is not None:
                raise stopped from error
            raise _endpoint_error(endpoint, error.message, error) from error
        except Exception as error:
            stopped = interrupted(error)
            if stopped is not None:
                raise stopped from error
            raise _endpoint_error(
                endpoint,
                f"DeepSeek returned an unprocessable response body: {error}",
                error,
            ) from error


__all__ = [
    "DEEPSEEK_DEFAULT_API_VERSION",
    "DEEPSEEK_DEFAULT_BASE_URL",
    "DEEPSEEK_DEFAULT_MAX_TOKENS",
    "DEEPSEEK_DEFAULT_MAX_USES",
    "DEEPSEEK_DEFAULT_MODEL",
    "DEEPSEEK_PROVIDER_ID",
    "DESCRIPTION",
    "DeepSeekSearchProvider",
    "citation_snippets",
    "map_anthropic_response",
]
