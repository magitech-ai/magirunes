"""Tests for the shared jev_service decision service and component."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from animas import Context

from mth_components.jev_service.component import apply
from mth_components.jev_service.service import (
    DECISION_RECORD_TYPE,
    JevAnswer,
    JevService,
)


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeClient:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.posts: list[dict[str, Any]] = []
        self.closed = False

    async def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
        self.posts.append({"url": url, "json": json})
        return _FakeResponse(self._payload)

    async def aclose(self) -> None:
        self.closed = True


def _payload() -> dict[str, Any]:
    return {
        "answers": {
            "action": {
                "type": "choice",
                "choice": "run",
                "confidence": 0.91,
                "probabilities": {"run": 0.94, "review": 0.0, "refuse": 0.06},
            }
        }
    }


@pytest.fixture
def ctx() -> Context:
    return Context()


def _service(
    ctx: Context, client: _FakeClient, config: dict[str, Any] | None = None
) -> JevService:
    return JevService(
        ctx,
        {"api_key": "k", **(config or {})},
        client_factory=lambda: client,
    )


def test_service_rejects_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="TYPESAFE_API_KEY"):
        JevService(Context(), {})


def test_service_rejects_duplicate(ctx: Context) -> None:
    _service(ctx, _FakeClient(_payload()))
    with pytest.raises(RuntimeError, match="already registered"):
        _service(ctx, _FakeClient(_payload()))


@pytest.mark.asyncio
async def test_system_one_posts_state_and_returns_raw_answers(ctx: Context) -> None:
    client = _FakeClient(_payload())
    service = _service(ctx, client)
    state = {"tool": "read_file", "arguments": {"path": "a"}}
    answers = await service.system_one(state, {"action": {"type": "choice"}})
    assert answers["action"]["choice"] == "run"
    assert client.closed is True
    assert client.posts[0]["json"]["state"] == state
    assert client.posts[0]["json"]["model"] == "jev-latest"


@pytest.mark.asyncio
async def test_system_one_commits_audit_record(ctx: Context) -> None:
    class _Session:
        def __init__(self) -> None:
            self.records: list[tuple[str, dict[str, Any]]] = []

        def append_plugin_record(self, record_type: str, data: dict[str, Any]) -> int:
            self.records.append((record_type, data))
            return len(self.records)

    session = _Session()
    client = _FakeClient(_payload())
    service = _service(ctx, client, {"model": "jev-1.14.0"})
    await service.system_one(
        {"tool": "read_file"},
        {"action": {"type": "choice"}},
        session=session,
        source="probe",
    )
    assert session.records[0][0] == DECISION_RECORD_TYPE
    record = session.records[0][1]
    assert record["source"] == "probe"
    assert record["model"] == "jev-1.14.0"
    assert record["state"] == {"tool": "read_file"}
    assert record["answers"]["action"]["choice"] == "run"


@pytest.mark.asyncio
async def test_choice_returns_typed_answer(ctx: Context) -> None:
    service = _service(ctx, _FakeClient(_payload()))
    answer = await service.choice({"tool": "read_file"}, "instructions", {"run": "yes"})
    assert answer == JevAnswer(
        choice="run",
        confidence=0.91,
        probabilities={"run": 0.94, "review": 0.0, "refuse": 0.06},
    )


@pytest.mark.asyncio
async def test_client_closed_on_failure(ctx: Context) -> None:
    class _Boom(_FakeClient):
        async def post(self, url: str, json: dict[str, Any]) -> _FakeResponse:
            raise httpx.ConnectError("down")

    client = _Boom({})
    service = _service(ctx, client)
    with pytest.raises(httpx.ConnectError):
        await service.system_one({}, {})
    assert client.closed is True


@pytest.mark.asyncio
async def test_default_client_factory_builds_authorized_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TYPESAFE_API_KEY", "env-key")
    ctx = Context()
    apply(ctx, endpoint="https://example.test/v1/systemone")
    await ctx.flush()
    service = ctx.get("jev", None, strict=True)
    client = service._client_factory()  # type: ignore[attr-defined]
    assert isinstance(client, httpx.AsyncClient)
    assert client.headers["Authorization"] == "Bearer env-key"
    assert str(client.base_url).rstrip("/") == "https://example.test/v1/systemone"
    await client.aclose()


@pytest.mark.asyncio
async def test_apply_uses_explicit_key(ctx: Context) -> None:
    apply(ctx, api_key="explicit")
    await ctx.flush()
    client = ctx.get("jev", None, strict=True)._client_factory()  # type: ignore[attr-defined]
    assert client.headers["Authorization"] == "Bearer explicit"
    await client.aclose()


@pytest.mark.asyncio
async def test_apply_reads_key_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TYPESAFE_API_KEY", "env-key")
    ctx = Context()
    apply(ctx)
    await ctx.flush()
    assert ctx.get("jev", None, strict=True).model == "jev-latest"
