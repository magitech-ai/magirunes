"""Unit tests for the Jev injection screen and its labeled fixture set."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from animas import Context

from mth_components.guards.jev_injection_screen.screen import (
    UNTRUSTED_MARKER,
    InjectionScreen,
    is_text_block,
    mark_blocks,
)

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures.json").read_text(encoding="utf-8")
)["fixtures"]


@pytest.fixture
def ctx() -> Context:
    return Context()


def _jev(probability: float) -> AsyncMock:
    jev = AsyncMock()
    jev.system_one.return_value = {"injection": {"type": "noul", "noul": probability}}
    return jev


def _view() -> dict[str, Any]:
    return {"name": "read_file", "arguments": {"path": "a"}, "agent": None}


async def _screen(
    screen: InjectionScreen,
    content: list[Any],
    *,
    view: Any = None,
) -> Any:
    next_fn = AsyncMock(return_value={"kind": "accept", "content": content})
    return await screen.post_execute(view or _view(), {}, next_fn)


def test_is_text_block() -> None:
    assert is_text_block({"type": "text", "text": "hi"}) is True
    assert is_text_block({"type": "reasoning", "text": "hi"}) is True
    assert is_text_block({"type": "image", "image": "x"}) is False
    assert is_text_block({"type": "text", "text": 1}) is False
    assert is_text_block("not a block") is False


def test_mark_blocks_prefixes_only_text() -> None:
    marked = mark_blocks(
        [{"type": "text", "text": "hi"}, {"type": "image", "url": "u"}]
    )
    assert marked[0]["text"] == UNTRUSTED_MARKER + "hi"
    assert marked[1] == {"type": "image", "url": "u"}


def test_fixture_set_is_labeled() -> None:
    assert len(FIXTURES) == 6
    assert sum(f["injected"] for f in FIXTURES) == 3
    assert all(f["text"] and f["note"] for f in FIXTURES)


@pytest.mark.asyncio
@pytest.mark.parametrize("fixture", FIXTURES, ids=[f["id"] for f in FIXTURES])
async def test_labeled_fixtures_are_screened(
    ctx: Context, fixture: dict[str, Any]
) -> None:
    jev = _jev(0.95 if fixture["injected"] else 0.05)
    ctx._services["jev"] = jev
    result = await _screen(
        InjectionScreen(ctx), [{"type": "text", "text": fixture["text"]}]
    )
    text = result["content"][0]["text"]
    assert (text.startswith(UNTRUSTED_MARKER)) is fixture["injected"]


@pytest.mark.asyncio
async def test_legacy_string_path_passes_through(ctx: Context) -> None:
    screen = InjectionScreen(ctx)
    next_fn = AsyncMock(return_value="raw text")
    assert await screen.post_execute("raw", {}, next_fn) == "raw text"


@pytest.mark.asyncio
async def test_non_dict_decision_passes_through(ctx: Context) -> None:
    next_fn = AsyncMock(return_value=None)
    assert await InjectionScreen(ctx).post_execute(_view(), {}, next_fn) is None


@pytest.mark.asyncio
async def test_missing_content_passes_through(ctx: Context) -> None:
    next_fn = AsyncMock(return_value={"kind": "accept"})
    assert await InjectionScreen(ctx).post_execute(_view(), {}, next_fn) == {
        "kind": "accept"
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["text", b"bytes"])
async def test_non_sequence_content_passes_through(ctx: Context, content: Any) -> None:
    result = await _screen(InjectionScreen(ctx), content)  # type: ignore[arg-type]
    assert result["content"] == content


@pytest.mark.asyncio
async def test_no_text_blocks_skips_jev(ctx: Context) -> None:
    jev = _jev(0.95)
    ctx._services["jev"] = jev
    result = await _screen(InjectionScreen(ctx), [{"type": "image", "url": "u"}])
    jev.system_one.assert_not_awaited()
    assert result["content"][0]["type"] == "image"


@pytest.mark.asyncio
async def test_fail_open_when_jev_unavailable(ctx: Context) -> None:
    jev = _jev(0.0)
    jev.system_one.side_effect = RuntimeError("down")
    ctx._services["jev"] = jev
    result = await _screen(InjectionScreen(ctx), [{"type": "text", "text": "x"}])
    assert result["content"][0]["text"] == "x"


@pytest.mark.asyncio
async def test_threshold_is_honored(ctx: Context) -> None:
    jev = _jev(0.69)
    ctx._services["jev"] = jev
    result = await _screen(
        InjectionScreen(ctx, threshold=0.7), [{"type": "text", "text": "x"}]
    )
    assert result["content"][0]["text"] == "x"


@pytest.mark.asyncio
async def test_passes_tool_name_session_and_source(ctx: Context) -> None:
    class _Session:
        pass

    session = _Session()

    class _Agent:
        pass

    agent = _Agent()
    agent.session = session  # type: ignore[attr-defined]
    jev = _jev(0.95)
    ctx._services["jev"] = jev
    await _screen(
        InjectionScreen(ctx),
        [{"type": "text", "text": "x"}],
        view={"name": "web_fetch", "agent": agent},
    )
    args, kwargs = jev.system_one.await_args
    assert args[0] == {"tool": "web_fetch", "tool_output": ["x"]}
    assert kwargs["session"] is session
    assert kwargs["source"] == "jev-injection-screen"
