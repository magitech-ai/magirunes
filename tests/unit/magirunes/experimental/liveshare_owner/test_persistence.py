"""Fail-closed owner state loading and serialized durable writes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from magirunes.experimental.liveshare_owner.persistence import (
    OwnerStateError,
    load_owner_state,
    normalize_relay_url,
    restored_session_ids,
    stored_access_mode,
    write_owner_state,
)


def stored_share(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "shareId": "s1",
        "sessionIds": ["session-1"],
        "sessionTitle": "Title",
        "accessMode": "open",
        "relay": "https://relay.example/base/",
        "gatewayToken": "gateway-token",
        "allowedSubjectIds": ["sub"],
        "createdAt": "2026-01-01T00:00:00Z",
    }
    base.update(overrides)
    return base


def test_normalize_relay_url() -> None:
    assert normalize_relay_url("https://relay.example/base/?x=1#y") == (
        "https://relay.example/base"
    )
    assert normalize_relay_url("http://relay.example/") == "http://relay.example"
    for value in ("", "/relative", "ftp://relay.example", "https://u:p@relay.example"):
        with pytest.raises(OwnerStateError):
            normalize_relay_url(value)


def test_legacy_reads() -> None:
    assert stored_access_mode("approval") == "selected"
    assert stored_access_mode("open") == "open"
    assert restored_session_ids({"sessionIds": ["a", "b"], "sessionId": "old"}) == [
        "a",
        "b",
    ]
    assert restored_session_ids({"sessionId": "old"}) == ["old"]
    assert restored_session_ids({"sessionIds": [], "sessionId": 3}) == []


async def test_missing_file_is_a_fresh_state(tmp_path: Path) -> None:
    state = load_owner_state(tmp_path / "missing.json")
    assert state.instance_id
    assert state.relay_url is None
    assert state.shares == {}
    assert state.pending_removals == {}


async def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "owner.json"
    await write_owner_state(path, "https://relay.example/", "instance-1", {}, {})
    state = load_owner_state(path)
    assert state.instance_id == "instance-1"
    assert state.relay_url == "https://relay.example"
    assert state.shares == {}
    share = load_owner_state(tmp_path / "absent.json")
    share.shares["s1"] = {
        "share_id": "s1",
        "session_ids": ["a", "b"],
        "session_title": "Title",
        "access_mode": "selected",
        "link": "https://relay.example/?shareId=s1",
        "relay": "https://relay.example",
        "gateway_token": "token",
        "allowed_subject_ids": ["sub"],
        "access": {
            "mode": "selected",
            "selected": [],
            "deployment_allowed_subject_ids": [],
            "share_allowed_subject_ids": [],
            "broadened_by_deployment_subjects": False,
            "identity_key_acl": True,
        },
        "revision": 4,
        "created_at": "2026-01-01T00:00:00Z",
        "expires_at": "2030-01-01T00:00:00Z",
        "allows_fork": True,
        "session_mode": "write",
        "viewer_plugins": [{"plugin": "fs", "mode": "all", "endpoints": None}],
        "viewer_plugin_access": "custom",
        "online": True,
    }
    share.pending_removals["s2"] = {
        "relay": "https://relay.example",
        "share_id": "s2",
        "gateway_token": "token-2",
    }
    await write_owner_state(
        path, share.relay_url, share.instance_id, share.shares, share.pending_removals
    )
    restored = load_owner_state(path)
    item = restored.shares["s1"]
    assert item["session_ids"] == ["a", "b"]
    assert item["session_mode"] == "write"
    assert item["allows_fork"] is True
    assert item["access"] is not None
    assert item["expires_at"] == "2030-01-01T00:00:00Z"
    assert item["viewer_plugins"] == [
        {"plugin": "fs", "mode": "all", "endpoints": None}
    ]
    assert item["viewer_plugin_access"] == "custom"
    assert restored.pending_removals["s2"]["gateway_token"] == "token-2"


async def test_minimal_record_defaults(tmp_path: Path) -> None:
    path = tmp_path / "owner.json"
    path.write_text(
        json.dumps({"shares": [stored_share(accessMode="approval")]}),
        encoding="utf-8",
    )
    state = load_owner_state(path)
    assert state.instance_id
    share = state.shares["s1"]
    assert share["access_mode"] == "selected"
    assert share["session_mode"] == "view"
    assert share["allows_fork"] is False
    assert share["online"] is False
    assert share["link"] == "https://relay.example/base/?shareId=s1"


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"relayUrl": 3, "shares": []}),
        json.dumps({"shares": "no"}),
        json.dumps({"shares": [3]}),
        json.dumps({"shares": [stored_share(shareId="")]}),
        json.dumps({"shares": [stored_share(sessionIds=[], sessionId=3)]}),
        json.dumps({"shares": [stored_share(sessionTitle=3)]}),
        json.dumps({"shares": [stored_share(accessMode="owner")]}),
        json.dumps({"shares": [stored_share(relay="")]}),
        json.dumps({"shares": [stored_share(gatewayToken="")]}),
        json.dumps({"shares": [stored_share(allowedSubjectIds=[3])]}),
        json.dumps({"shares": [stored_share(createdAt=3)]}),
        json.dumps({"shares": [stored_share(expiresAt=3)]}),
        json.dumps({"shares": [stored_share(allowsFork="yes")]}),
        json.dumps({"shares": [stored_share(sessionMode="owner")]}),
        json.dumps({"shares": [stored_share(access=3)]}),
        json.dumps(
            {"shares": [stored_share(access={"mode": "owner", "selected": []})]}
        ),
        json.dumps({"shares": [stored_share(access={"mode": "open", "selected": 3})]}),
        json.dumps(
            {"shares": [stored_share(access={"mode": "open", "selected": [3]})]}
        ),
        json.dumps({"shares": [], "pendingRemovals": 3}),
        json.dumps({"shares": [], "pendingRemovals": [3]}),
        json.dumps({"shares": [], "pendingRemovals": [{"relay": ""}]}),
        json.dumps(
            {
                "shares": [],
                "pendingRemovals": [
                    {"relay": "https://r", "shareId": "s", "gatewayToken": ""}
                ],
            }
        ),
        json.dumps(
            {
                "shares": [],
                "pendingRemovals": [
                    {
                        "relay": "not a url",
                        "shareId": "s",
                        "gatewayToken": "t",
                    }
                ],
            }
        ),
        json.dumps({"shares": [stored_share(viewerPlugins=3)]}),
        json.dumps({"shares": [stored_share(viewerPlugins=[3])]}),
        json.dumps({"shares": [stored_share(viewerPlugins=[{"plugin": ""}])]}),
        json.dumps(
            {
                "shares": [
                    stored_share(viewerPlugins=[{"plugin": "fs", "mode": "owner"}])
                ]
            }
        ),
        json.dumps(
            {
                "shares": [
                    stored_share(
                        viewerPlugins=[
                            {"plugin": "fs", "mode": "all", "endpoints": [3]}
                        ]
                    )
                ]
            }
        ),
    ],
)
async def test_invalid_state_is_refused(tmp_path: Path, content: str) -> None:
    path = tmp_path / "owner.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(OwnerStateError) as raised:
        load_owner_state(path)
    assert raised.value.code in ("invalid-state", "relay-url-scheme")


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows has no POSIX permission bits"
)
async def test_state_file_permissions(tmp_path: Path) -> None:
    path = tmp_path / "owner.json"
    await write_owner_state(path, None, "i", {}, {})
    assert path.stat().st_mode & 0o777 == 0o600


async def test_failed_write_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: Any
) -> None:
    path = tmp_path / "owner.json"

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(json, "dump", fail)
    with pytest.raises(OSError):
        await write_owner_state(path, None, "i", {}, {})
    assert list(tmp_path.iterdir()) == []
