"""Shared ``ctx.jev`` service for TypeSafe System One decisions.

Owns the API key, model/endpoint configuration, one lazily created HTTP client,
and a single audit path for every Jev call. Feature components consume this
service; none of them handle credentials or transport themselves.

Model-visible inputs are reconstructable from the session log: when a caller
passes a session, every call commits a ``plugin:jev_service/decision`` record carrying
the state, the questions and the answer.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx
from animas import Context, Service

DEFAULT_MODEL = "jev-latest"
DEFAULT_ENDPOINT = "https://api.typesafe.ai/v1/systemone"
DEFAULT_TIMEOUT_SECONDS = 30.0
API_KEY_ENV = "TYPESAFE_API_KEY"
DECISION_RECORD_TYPE = "plugin:jev_service/decision"


@dataclass(frozen=True)
class JevAnswer:
    """A parsed Choice answer: label, certainty and full distribution."""

    choice: str
    confidence: float
    probabilities: dict[str, float]


ClientFactory = Callable[[], httpx.AsyncClient]


def _default_client_factory(
    api_key: str, endpoint: str, timeout: float
) -> ClientFactory:
    def _factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            base_url=endpoint,
            timeout=timeout,
        )

    return _factory


class JevService(Service):
    """``ctx.jev``: one configured, auditable path to the Jev endpoint."""

    def __init__(
        self,
        ctx: Context,
        config: Mapping[str, Any] | None = None,
        *,
        client_factory: ClientFactory | None = None,
    ) -> None:
        if ctx.get("jev", None, strict=False) is not None:
            raise RuntimeError("jev service already registered")
        super().__init__(ctx, "jev")
        cfg = dict(config or {})
        api_key = cfg.get("api_key") or os.environ.get(API_KEY_ENV, "")
        if not api_key:
            raise RuntimeError(
                f"jev: set {API_KEY_ENV} or pass api_key in component config"
            )
        self.model = str(cfg.get("model") or DEFAULT_MODEL)
        self.endpoint = str(cfg.get("endpoint") or DEFAULT_ENDPOINT)
        self._client_factory = client_factory or _default_client_factory(
            api_key, self.endpoint, DEFAULT_TIMEOUT_SECONDS
        )

    async def system_one(
        self,
        state: Any,
        questions: Mapping[str, Any],
        *,
        session: Any | None = None,
        source: str = "",
    ) -> dict[str, dict[str, Any]]:
        """Ask one or more typed questions about *state* in a single request."""
        body = {
            "model": self.model,
            "state": state,
            "questions": dict(questions),
        }
        client = self._client_factory()
        try:
            response = await client.post(self.endpoint, json=body)
            response.raise_for_status()
            data = response.json()
        finally:
            await client.aclose()
        answers = {name: dict(answer) for name, answer in data["answers"].items()}
        if session is not None:
            session.append_plugin_record(
                DECISION_RECORD_TYPE,
                {
                    "source": source,
                    "model": self.model,
                    "state": state,
                    "questions": dict(questions),
                    "answers": answers,
                },
            )
        return answers

    async def choice(
        self,
        state: Any,
        instructions: str,
        criteria: Mapping[str, str],
        *,
        session: Any | None = None,
        source: str = "",
    ) -> JevAnswer:
        """Ask one Choice question and return its typed answer."""
        answers = await self.system_one(
            state,
            {
                "action": {
                    "type": "choice",
                    "instructions": instructions,
                    "criteria": dict(criteria),
                }
            },
            session=session,
            source=source,
        )
        answer = answers["action"]
        return JevAnswer(
            choice=str(answer["choice"]),
            confidence=float(answer["confidence"]),
            probabilities={
                str(name): float(value)
                for name, value in answer["probabilities"].items()
            },
        )


__all__ = [
    "API_KEY_ENV",
    "DECISION_RECORD_TYPE",
    "DEFAULT_ENDPOINT",
    "DEFAULT_MODEL",
    "DEFAULT_TIMEOUT_SECONDS",
    "JevAnswer",
    "JevService",
]
