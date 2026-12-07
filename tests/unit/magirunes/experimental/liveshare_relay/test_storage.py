"""Share storage backends for the relay."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from magirunes.experimental.liveshare_relay.storage import (
    InMemoryRelayStorage,
    JsonFileRelayStorage,
)
from magirunes.experimental.liveshare_relay.types import ShareRecord


def make_share(share_id: str = "s1") -> ShareRecord:
    return {
        "share_id": share_id,
        "owner_key": "prov:tenant:owner",
        "session_ids": ["session-1"],
        "session_title": "Title",
        "relay": "https://relay.example",
        "gateway_token_hash": "hash",
        "access_mode": "open",
        "allowed_subject_ids": [],
        "session_mode": "view",
        "allows_fork": False,
        "expires_at": None,
        "revision": 1,
        "created_at": "2026-01-01T00:00:00Z",
    }


async def test_in_memory_storage() -> None:
    storage = InMemoryRelayStorage()
    assert await storage.get("s1") is None
    assert await storage.all() == []
    share = make_share()
    await storage.put(share)
    assert await storage.get("s1") is share
    assert await storage.all() == [share]
    await storage.delete("s1")
    assert await storage.get("s1") is None
    await storage.delete("s1")


async def test_json_storage_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "shares.json"
    storage = JsonFileRelayStorage(path)
    assert await storage.all() == []
    share = make_share()
    await storage.put(share)
    assert path.is_file()
    restored = JsonFileRelayStorage(path)
    assert await restored.get("s1") == share
    await restored.delete("s1")
    assert await JsonFileRelayStorage(path).all() == []


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"version": 2, "shares": []}),
        json.dumps({"version": 1}),
        json.dumps({"version": 1, "shares": [None, 3]}),
    ],
)
async def test_unreadable_document_reads_as_empty(tmp_path: Path, content: str) -> None:
    path = tmp_path / "shares.json"
    path.write_text(content, encoding="utf-8")
    assert await JsonFileRelayStorage(path).all() == []


async def test_failed_commit_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: Any
) -> None:
    path = tmp_path / "shares.json"
    storage = JsonFileRelayStorage(path)
    monkeypatch.setattr(
        json, "dump", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk"))
    )
    with pytest.raises(OSError):
        await storage.put(make_share())
    assert list(tmp_path.iterdir()) == []
