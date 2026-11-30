# ruff: noqa: E501, PLC0415
"""Fetch optional popularity counts separately from immutable metadata.

Ports ``apps/plugin-market-generator/src/metrics.ts``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote, urlparse

PUBLIC_NPM_REGISTRY = "https://registry.npmjs.org/"
METRIC_DECLARATIONS = {
    "github_stars": {
        "title": {"en": "GitHub stars", "zh": "GitHub 星标数"},
        "order": "desc",
    },
    "npm_weekly_downloads": {
        "title": {"en": "npm weekly downloads", "zh": "npm 周下载量"},
        "order": "desc",
    },
}
HttpGet = Callable[[str, dict[str, str] | None], Awaitable[Any]]


def metric_reader(
    registry: str,
    warn: Callable[[str], None],
    github_token: str | None = None,
    http_get: HttpGet | None = None,
    timeout_ms: int = 30000,
) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
    """Create a per-run reader that shares requests for the same repository or package."""
    fetch = http_get or (
        lambda url, headers: _default_http_get(url, headers, timeout_ms)
    )
    requests: dict[str, Any] = {}

    async def count(url: str, field: str) -> int | None:
        authenticated = (
            github_token is not None and urlparse(url).netloc == "api.github.com"
        )
        headers = {"Authorization": f"Bearer {github_token}"} if authenticated else None
        try:
            response = await fetch(url, headers)
            if response.status_code != 200:
                warn(f"{url}: HTTP {response.status_code}; metric omitted")
                return None
            value = response.payload
        except Exception as error:
            warn(f"{url}: {error}; metric omitted")
            return None
        result = value.get(field) if isinstance(value, dict) else None
        if isinstance(result, int) and not isinstance(result, bool) and result >= 0:
            return result
        warn(f"{url}: {field} must be a non-negative safe integer; metric omitted")
        return None

    def shared(url: str, field: str) -> Any:
        if url not in requests:
            requests[url] = asyncio.ensure_future(count(url, field))
        return requests[url]

    async def read(entry: dict[str, Any]) -> dict[str, Any]:
        sort_keys: dict[str, int] = {}
        source = entry["versions"][0]["source"] if entry.get("versions") else None
        repository_url = (
            source.get("url")
            if source and source.get("type") == "git"
            else entry.get("repository", {}).get("url")
        )
        repository = urlparse(repository_url) if repository_url else None
        match = None
        if repository is not None and repository.netloc == "github.com":
            parts = [part for part in repository.path.split("/") if part]
            if len(parts) == 2:  # pragma: no cover
                match = parts
        if github_token is not None and match is not None:
            stars = await shared(
                f"https://api.github.com/repos/{match[0]}/{match[1].removesuffix('.git')}",
                "stargazers_count",
            )
            if stars is not None:  # pragma: no cover
                sort_keys["github_stars"] = stars
        if registry == PUBLIC_NPM_REGISTRY and any(
            version["source"].get("type") == "npm" for version in entry["versions"]
        ):
            downloads = await shared(
                f"https://api.npmjs.org/downloads/point/last-week/{quote(entry['name'])}",
                "downloads",
            )
            if downloads is not None:
                sort_keys["npm_weekly_downloads"] = downloads
        return (
            entry
            if not sort_keys
            else {
                **entry,
                "metadata": {**entry.get("metadata", {}), "sortKeys": sort_keys},
            }
        )

    return read


async def _default_http_get(
    url: str, headers: dict[str, str] | None, timeout_ms: int = 30000
) -> Any:
    import httpx

    async with httpx.AsyncClient(
        follow_redirects=False, timeout=timeout_ms / 1000
    ) as client:
        response = await client.get(url, headers=headers)
        return _Response(
            response.status_code, json.loads(response.text) if response.text else None
        )


class _Response:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self.payload = payload


__all__ = ["METRIC_DECLARATIONS", "PUBLIC_NPM_REGISTRY", "metric_reader"]
