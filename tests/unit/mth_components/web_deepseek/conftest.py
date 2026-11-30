"""Shared probes for the DeepSeek Web provider components."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from mth_components.web_deepseek.component import SimpleAuthorization
from mth_components.web_deepseek.transport import HttpResponse


class FakeSignal:
    """A minimal cooperative cancellation token."""

    def __init__(self) -> None:
        self._aborted = False
        self.reason: Any = None
        self._listeners: list[Callable[[], None]] = []

    @property
    def aborted(self) -> bool:
        return self._aborted

    def abort(self, reason: Any = None) -> None:
        self._aborted = True
        self.reason = reason
        for listener in list(self._listeners):
            listener()

    def on_abort(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(callback)

        def remove() -> None:
            if callback in self._listeners:
                self._listeners.remove(callback)

        return remove


class KeySource:
    """A key credential bound to one endpoint, recording reads."""

    kind = "api-key"

    def __init__(
        self, endpoint: str, key: str | None, fail: Exception | None = None
    ) -> None:
        self.endpoint = endpoint
        self.key = key
        self.fail = fail
        self.configured_calls = 0
        self.resolve_calls = 0
        self.revoked: FakeSignal | None = None

    async def configured(self) -> bool:
        self.configured_calls += 1
        return bool(self.key)

    async def resolve(self, signal: Any = None) -> Any:
        self.resolve_calls += 1
        if self.fail is not None:
            raise self.fail
        if not self.key:
            return None
        return SimpleAuthorization(
            kind="api-key",
            endpoint=self.endpoint,
            headers={"authorization": f"Bearer {self.key}"},
            revoked=self.revoked,
        )


class AccountSource:
    """An account credential bound to one endpoint, recording reads."""

    kind = "account"

    def __init__(
        self, endpoint: str, token: str | None, fail: Exception | None = None
    ) -> None:
        self.endpoint = endpoint
        self.token = token
        self.fail = fail
        self.rejected: list[str] = []
        self.revoked: FakeSignal | None = None

    async def configured(self) -> bool:
        if self.fail is not None:
            raise self.fail
        return bool(self.token)

    async def resolve(self, signal: Any = None) -> Any:
        if self.fail is not None:
            raise self.fail
        if not self.token:
            return None

        async def reject() -> None:
            self.rejected.append(self.token or "")

        return SimpleAuthorization(
            kind="account",
            endpoint=self.endpoint,
            headers={"x-dsh-auth-token": self.token},
            revoked=self.revoked,
            reject=reject,
        )


def capture(*responses: HttpResponse | Exception) -> tuple[Any, list[dict[str, Any]]]:
    """Build an HTTP transport that records calls and replays responses."""
    calls: list[dict[str, Any]] = []

    async def post(
        url: str, headers: dict[str, str], body: str, signal: Any = None
    ) -> HttpResponse:
        calls.append(
            {"url": url, "headers": headers, "body": json.loads(body), "signal": signal}
        )
        response = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(response, Exception):
            raise response
        return response

    return post, calls


def response(payload: Any, status: int = 200) -> HttpResponse:
    """Build a transport response."""
    return HttpResponse(status, payload)


@pytest.fixture
def no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear DeepSeek credential environment variables for a probe."""
    for name in ("DEEPSEEK_API_KEY", "DEEPSEEK_SEARCH_BASE_URL", "DEEPSEEK_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
