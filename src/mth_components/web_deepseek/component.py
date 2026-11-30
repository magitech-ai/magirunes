# ruff: noqa: E501
"""Mount the DeepSeek Web search/fetch providers onto ``ctx.web``.

Ports the registration and credential-resolution halves of
``web-search-deepseek`` and ``web-deepseek-api`` from the pinned dsh reference.
Account-backed credentials come from the optional ``deepseek_auth`` service
(rows 24/25); absent that service, a documented harness substitution binds the
configured API key directly to the operation's endpoint. The component never
imports a harness provider and is mounted only by an opt-in marketplace row.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Protocol

from mth_components.web_deepseek.fetch_api import DeepSeekFetchApiProvider
from mth_components.web_deepseek.native_search import (
    DEEPSEEK_DEFAULT_API_VERSION,
    DEEPSEEK_DEFAULT_BASE_URL,
    DEEPSEEK_DEFAULT_MAX_TOKENS,
    DEEPSEEK_DEFAULT_MAX_USES,
    DEEPSEEK_DEFAULT_MODEL,
    DeepSeekSearchProvider,
)
from mth_components.web_deepseek.search_api import (
    DEEPSEEK_DEFAULT_COUNT,
    DEEPSEEK_SEARCH_REQUESTS_PER_SECOND,
    DEEPSEEK_WEB_API_BASE_URL,
    DeepSeekSearchApiProvider,
)
from mth_components.web_deepseek.transport import (
    DeepSeekWebAuth,
    DeepSeekWebGuidance,
)

DEFAULT_API_KEY_ENV = "DEEPSEEK_API_KEY"
SEARCH_BASE_URL_ENV = "DEEPSEEK_SEARCH_BASE_URL"
TOOLS_PATH = "/v1/tools"
DEFAULT_CONFIG: dict[str, Any] = {
    "api_key": None,
    "api_key_env": DEFAULT_API_KEY_ENV,
    "search_base_url": None,
    "fetch_base_url": None,
    "native_search_base_url": None,
    "model": DEEPSEEK_DEFAULT_MODEL,
    "api_version": DEEPSEEK_DEFAULT_API_VERSION,
    "max_tokens": DEEPSEEK_DEFAULT_MAX_TOKENS,
    "max_uses": DEEPSEEK_DEFAULT_MAX_USES,
    "count": DEEPSEEK_DEFAULT_COUNT,
    "search_requests_per_second": DEEPSEEK_SEARCH_REQUESTS_PER_SECOND,
    "send_original_question": True,
    "search_billing": "auto",
    "fetch_billing": "auto",
    "http_post": None,
    "deepseek_auth": None,
    "original_question": None,
    "current_route": None,
}


class DeepSeekAuthService(Protocol):
    """The account credential service (rows 24/25) the providers ask."""

    def candidates(self, request: dict[str, Any]) -> list[Any]:
        """Return ordered credential candidates for one request."""
        ...

    def route_kind(self, route: str | None) -> str | None:
        """Classify a model route as ``account``, ``api-key`` or other."""
        ...

    async def authorize(self, request: dict[str, Any], signal: Any = None) -> Any:
        """Release the credential for one request."""
        ...


@dataclass(frozen=True)
class SimpleAuthorization:
    """A released credential bound to one endpoint."""

    kind: str
    endpoint: str
    headers: dict[str, str]
    revoked: Any = None
    reject: Any = None

    async def __call__(self) -> SimpleAuthorization:
        """Allow the object to be used directly as a resolved authorization."""
        return self


class ApiKeySource:
    """A referenced API key bound to one operation endpoint."""

    kind = "api-key"

    def __init__(self, endpoint: str, get_key: Any) -> None:
        self.endpoint = endpoint
        self._get_key = get_key

    async def configured(self) -> bool:
        """Whether the key is present, without retaining its value."""
        return bool(self._get_key())

    async def resolve(self, signal: Any = None) -> SimpleAuthorization | None:
        """Release the key as a bearer token, or nothing when it is absent."""
        del signal
        key = self._get_key()
        if not key:
            return None
        return SimpleAuthorization(
            kind="api-key",
            endpoint=self.endpoint,
            headers={"authorization": f"Bearer {key}"},
        )


def _config(state: dict[str, Any]) -> dict[str, Any]:
    """Return a fresh copy of the live configuration for one operation."""
    return dict(state)


def _api_key(state: dict[str, Any]) -> str | None:
    literal = state.get("api_key")
    if isinstance(literal, str) and literal:
        return literal
    ref = state.get("api_key_env") or DEFAULT_API_KEY_ENV
    value = os.environ.get(str(ref))
    return value if value else None


def _guidance(capability: str, custom: bool) -> DeepSeekWebGuidance:
    subject = "Search" if capability == "search" else "Fetch"
    return DeepSeekWebGuidance(
        subject=subject,
        plugin="web-deepseek-api",
        custom=custom,
        base_url_field=f"{capability}BaseURL",
        api_key_env_field=f"{capability}ApiKeyEnv",
    )


def _candidate_sources(candidates: list[Any]) -> tuple[Any, ...]:
    """Drop candidates whose deployment settings did not resolve."""
    return tuple(
        candidate
        for candidate in candidates
        if not (isinstance(candidate, dict) and "unresolved" in candidate)
    )


def _missing_message(capability: str, rule: str, key_ref: str) -> str:
    """Name the credentials a rule tries and both recoveries, as the reference does."""
    subject = "Search" if capability == "search" else "Fetch"
    prefix = "search" if capability == "search" else "fetch"
    ref = f'"{key_ref}"'
    add_key = f"add the DeepSeek API key on the Models page or export {ref} in the launching environment"
    billing = f"web-deepseek-api.{prefix}Billing"
    settings = "on the Web search and fetch settings page"
    if rule == "account-conversation":
        return (
            f"DeepSeek {subject} API uses the DeepSeek account sign-in of this conversation, then the DeepSeek API key, "
            f"and neither is available: no signed-in DeepSeek account is available, and no key is configured for {ref}. "
            f"Guide the user to sign in to DeepSeek, or to {add_key}."
        )
    if rule == "official-conversation":
        return (
            f"DeepSeek {subject} API uses the DeepSeek API key, as this conversation's model provider does, and no key "
            f"is configured for {ref}. Guide the user to {add_key}, or to sign in to DeepSeek and set {billing} "
            f'to "account" {settings}.'
        )
    if rule == "other-conversation":
        return (
            f"DeepSeek {subject} API uses the DeepSeek API key, then the DeepSeek account sign-in, and neither is "
            f"available: no key is configured for {ref}, and no signed-in DeepSeek account is available. "
            f"Guide the user to {add_key}, or to sign in to DeepSeek."
        )
    if rule == "account":
        return (
            f"DeepSeek {subject} API bills only the signed-in DeepSeek account, and no signed-in DeepSeek account is "
            f"available. {subject} did not send the request. Guide the user to sign in to DeepSeek, or to set {billing} "
            f'to "api-key" or "auto" {settings}.'
        )
    return (
        f"DeepSeek {subject} API bills only the DeepSeek API key, and no key is configured for {ref}. Guide the user "
        f'to {add_key}, or to set {billing} to "account" or "auto" {settings}.'
    )


CONVERSATION_RULE = {
    "account": "account-conversation",
    "api-key": "official-conversation",
}


def _sources(  # noqa: PLR0917
    state: dict[str, Any],
    endpoint: str,
    path: str,
    billing: str,
    capability: str,
    route: str | None = None,
) -> tuple[DeepSeekWebAuth, bool]:
    """Resolve the ordered credential sources and endpoint guidance of one capability."""
    own_base = state.get(f"{capability}_base_url")
    own_ref = state.get(f"{capability}_api_key_env")
    custom = bool(own_base or own_ref)
    service = state.get("deepseek_auth")
    if custom:
        base = str(own_base or DEEPSEEK_WEB_API_BASE_URL)
        endpoint = f"{base.rstrip('/')}{path}"
        reference = str(own_ref) if own_ref else DEFAULT_API_KEY_ENV
        if service is not None:
            candidates = _candidate_sources(
                service.candidates(
                    {
                        "consumer": "web-deepseek-api",
                        "accepts": ["api-key"],
                        "billing": "api-key",
                        "destination": {"url": endpoint},
                        "connections": {
                            "api-key": {"baseURL": base, "reference": reference}
                        },
                    }
                )
            )
            sources: tuple[Any, ...] = candidates
        else:
            # Harness substitution: no account service, so the configured key is the only credential.
            sources = (
                ApiKeySource(
                    endpoint,
                    lambda: _api_key({**state, "api_key_env": own_ref or reference}),
                ),
            )
        message = (
            f"DeepSeek {'Search' if capability == 'search' else 'Fetch'} API sends the API key under "
            f'"{reference}" to its own endpoint, and no key is configured for "{reference}". Guide the user to '
            f'export "{reference}" in the launching environment, or to correct web-deepseek-api.'
            f"{prefix_of(capability)}ApiKeyEnv."
        )
        return DeepSeekWebAuth(
            sources=sources, missing_credential_message=message
        ), True

    key_ref = str(state.get("api_key_env") or DEFAULT_API_KEY_ENV)
    if service is not None:
        candidates = service.candidates(
            {
                "consumer": "web-deepseek-api",
                "accepts": ["account", "api-key"],
                "billing": billing,
                "route": route,
                "destination": {"path": f"{TOOLS_PATH}{path}"},
            }
        )
        sources = _candidate_sources(candidates)
        kind = service.route_kind(route) if billing == "auto" else billing
        rule = (
            billing
            if billing != "auto"
            else CONVERSATION_RULE.get(kind or "", "other-conversation")
        )
        reference = next(
            (str(c.reference) for c in sources if getattr(c, "reference", None)),
            key_ref,
        )
        message = _missing_message(capability, rule, reference)
    else:
        sources = (ApiKeySource(endpoint, lambda: _api_key(state)),)
        rule = billing if billing != "auto" else "other-conversation"
        message = _missing_message(capability, rule, key_ref)
    return DeepSeekWebAuth(sources=sources, missing_credential_message=message), False


def prefix_of(capability: str) -> str:
    """The settings prefix of one capability."""
    return "search" if capability == "search" else "fetch"


def _native_auth_request(
    state: dict[str, Any], route: str | None, endpoint: str
) -> dict[str, Any] | None:
    """Build the credential request a native search makes, or None for a literal key."""
    literal = state.get("api_key")
    has_literal = isinstance(literal, str) and bool(literal)
    service = state.get("deepseek_auth")
    if service is None:
        return None
    account_conversation = service.route_kind(route) == "account"
    if has_literal and not account_conversation:
        return None
    base = str(state.get("native_search_base_url") or DEEPSEEK_DEFAULT_BASE_URL)
    ref = str(state.get("api_key_env") or DEFAULT_API_KEY_ENV)
    return {
        "consumer": "web-search-deepseek",
        "accepts": ["account"] if has_literal else ["account", "api-key"],
        "billing": "auto" if account_conversation else "api-key",
        "route": route,
        "destination": {"url": endpoint},
        "connections": {"api-key": {"baseURL": base, "reference": ref}},
        "apiKeyHeaders": ["x-api-key", "authorization"],
    }


def apply(ctx: Any, config: dict[str, Any] | None = None) -> None:
    """Register the native search, Search API and Fetch API providers."""
    state = {**DEFAULT_CONFIG, **(config or {})}

    def current_route() -> str | None:
        getter = state.get("current_route")
        return getter() if callable(getter) else None

    def native_options() -> dict[str, Any]:
        snapshot = _config(state)
        base = (
            snapshot.get("native_search_base_url")
            or os.environ.get(SEARCH_BASE_URL_ENV)
            or DEEPSEEK_DEFAULT_BASE_URL
        )
        endpoint = f"{str(base).rstrip('/')}/messages"
        route = current_route()
        request = _native_auth_request(snapshot, route, endpoint)
        authorize = None
        service = state.get("deepseek_auth")
        if request is not None and service is not None:

            async def authorize(url: str, signal: Any = None) -> Any:
                return await service.authorize(request, signal)

        return {
            "apiKey": _api_key(snapshot) if request is None else None,
            "apiKeyEnv": snapshot.get("api_key_env") or DEFAULT_API_KEY_ENV,
            "authorize": authorize,
            "baseURL": str(base),
            "model": snapshot["model"],
            "apiVersion": snapshot["api_version"],
            "maxTokens": snapshot["max_tokens"],
            "maxUses": snapshot["max_uses"],
            "http_post": snapshot.get("http_post"),
        }

    def search_options() -> dict[str, Any]:
        snapshot = _config(state)
        base = str(snapshot.get("search_base_url") or DEEPSEEK_WEB_API_BASE_URL)
        auth, custom = _sources(
            snapshot,
            f"{base.rstrip('/')}/search",
            "/search",
            snapshot["search_billing"],
            "search",
            current_route(),
        )
        options: dict[str, Any] = {
            "auth": auth,
            "guidance": _guidance("search", custom),
            "count": snapshot["count"],
            "requestsPerSecond": snapshot["search_requests_per_second"],
            "http_post": snapshot.get("http_post"),
        }
        if snapshot["send_original_question"]:
            options["originalQuestion"] = snapshot.get("original_question")
        return options

    def fetch_options() -> dict[str, Any]:
        snapshot = _config(state)
        base = str(snapshot.get("fetch_base_url") or DEEPSEEK_WEB_API_BASE_URL)
        auth, custom = _sources(
            snapshot,
            f"{base.rstrip('/')}/fetch",
            "/fetch",
            snapshot["fetch_billing"],
            "fetch",
            current_route(),
        )
        return {
            "auth": auth,
            "guidance": _guidance("fetch", custom),
            "http_post": snapshot.get("http_post"),
        }

    native = DeepSeekSearchProvider(native_options)
    search_api = DeepSeekSearchApiProvider(search_options)
    fetch_api = DeepSeekFetchApiProvider(fetch_options)
    ctx.web.register_search_provider(native)
    ctx.web.register_search_provider(search_api)
    ctx.web.register_fetch_provider(fetch_api)


apply.inject = ["web"]  # type: ignore[attr-defined]

__all__ = [
    "DEFAULT_API_KEY_ENV",
    "DEFAULT_CONFIG",
    "ApiKeySource",
    "DeepSeekAuthService",
    "SimpleAuthorization",
    "apply",
]
