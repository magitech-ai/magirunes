"""Behavioral equivalence with pinned Liveshare share-model tests."""

from __future__ import annotations

from magirunes.experimental.liveshare import (
    PAGE_WIDE_REFUSALS,
    SESSION_MODES,
    read_access,
    read_offered_plugins,
    read_plugin_access,
    read_session_mode,
    read_viewer_capabilities,
    read_viewer_policies,
)


def test_capability_reader() -> None:
    assert read_viewer_capabilities({"capabilities": {"sessionMode": "view"}}) == {
        "mode": "view"
    }
    assert read_viewer_capabilities(
        {"capabilities": {"sessionMode": "fork-readonly"}}
    ) == {"mode": "view"}
    assert read_viewer_capabilities({"capabilities": {"sessionMode": "write"}}) == {
        "mode": "write"
    }
    assert read_viewer_capabilities(
        {
            "capabilities": {
                "sessionMode": "write",
                "sessionModeReason": "share-stopped",
            }
        }
    ) == {"mode": "write", "reason": "share-stopped"}
    for capabilities in (
        {"readOnly": True},
        {"sessionMode": "owner"},
        {"sessionMode": 3},
        {"fork": {"allowed": True}},
        {"fork": {"allowed": False, "reason": "fork-not-permitted"}},
        {"sessionMode": "owner", "fork": {"allowed": True}},
    ):
        assert read_viewer_capabilities({"capabilities": capabilities}) == (
            {"mode": "view", "reason": "fork-not-permitted"}
            if capabilities.get("fork")
            == {"allowed": False, "reason": "fork-not-permitted"}
            else {"mode": "view"}
        )
    assert read_viewer_capabilities(
        {
            "capabilities": {
                "sessionMode": "future-tier",
                "sessionModeReason": "share-stopped",
            }
        }
    ) == {"mode": "view", "reason": "share-stopped"}
    for context in (None, {"capabilities": "write"}, 3, "x", []):
        assert read_viewer_capabilities(context) == {
            "mode": "view",
            "unconfirmed": True,
        }
    assert read_session_mode("write") == "write"
    assert read_session_mode("bogus") is None
    assert SESSION_MODES == ("view", "write")
    assert {
        "share-stopped",
        "share-expired",
        "viewer-not-authorized",
    } == PAGE_WIDE_REFUSALS


def test_access_reader() -> None:
    assert read_access(
        {
            "mode": "selected",
            "selected": [{"subjectId": "a"}, {"subjectId": "b"}],
            "deploymentAllowedSubjectIds": ["c"],
        }
    ) == {"mode": "selected", "selectedCount": 2, "deploymentCount": 1}
    assert read_access(
        {"mode": "open", "selected": [], "deploymentAllowedSubjectIds": []}
    ) == {
        "mode": "open",
        "selectedCount": 0,
        "deploymentCount": 0,
    }
    for refused in (
        None,
        "selected",
        3,
        {},
        {"mode": "everyone", "selected": [], "deploymentAllowedSubjectIds": []},
        {"mode": "open", "selected": [], "deploymentAllowedSubjectIds": "all"},
    ):
        assert read_access(refused) is None


def test_offered_plugins() -> None:
    assert read_offered_plugins(
        [
            {
                "plugin": "ui-chat",
                "package": "@deepseek-ai/dsh-client-ui-chat",
                "endpoints": ["session/list"],
            }
        ]
    ) == [
        {
            "plugin": "ui-chat",
            "package": "@deepseek-ai/dsh-client-ui-chat",
            "endpoints": ["session/list"],
        }
    ]
    assert read_offered_plugins(
        [{"plugin": "ui-chat", "package": "", "endpoints": ["session/list"]}]
    ) == [
        {"plugin": "ui-chat", "endpoints": ["session/list"]},
    ]
    assert read_offered_plugins(
        [
            {"endpoints": ["session/list"]},
            {"plugin": "", "endpoints": []},
            {"plugin": "no-endpoints"},
            {"plugin": "bad-entry", "endpoints": ["session/list", 3]},
            {"plugin": "ui-chat", "endpoints": []},
        ]
    ) == [{"plugin": "ui-chat", "endpoints": []}]
    for empty in (None, "ui-chat", 3):
        assert read_offered_plugins(empty) == []
    assert read_offered_plugins([None, "ui-chat"]) == []
    assert read_offered_plugins(
        [
            {
                "plugin": "ui-chat",
                "endpoints": ["ui-chat/send"],
                "titles": {"zh": "聊天", "en": ""},
                "descriptions": {"ui-chat/send": "发送消息", "ui-chat/empty": ""},
            }
        ]
    ) == [
        {
            "plugin": "ui-chat",
            "endpoints": ["ui-chat/send"],
            "titles": {"zh": "聊天"},
            "descriptions": {"ui-chat/send": "发送消息"},
        }
    ]
    assert read_offered_plugins(
        [
            {
                "plugin": "plain",
                "endpoints": ["plain/send"],
                "titles": ["bad"],
                "descriptions": {"only": ""},
            }
        ]
    ) == [{"plugin": "plain", "endpoints": ["plain/send"]}]


def test_viewer_policies() -> None:
    assert read_viewer_policies(
        [
            {"plugin": "ui-chat", "mode": "all"},
            {"plugin": "job", "mode": "none"},
            {"plugin": "files", "mode": "selected", "endpoints": ["files/read"]},
        ]
    ) == [
        {"plugin": "ui-chat", "mode": "all"},
        {"plugin": "job", "mode": "none"},
        {"plugin": "files", "mode": "selected", "endpoints": ["files/read"]},
    ]
    assert (
        read_viewer_policies(
            [
                {"plugin": "ui-chat", "readable": ["session/list"], "writable": []},
                {"plugin": "job", "mode": "sometimes"},
                {"plugin": "files", "mode": "selected", "endpoints": [3]},
                {"plugin": "", "mode": "all"},
            ]
        )
        == []
    )
    assert read_viewer_policies(None) == []
    assert read_viewer_policies([None, "bad"]) == []


def test_plugin_access() -> None:
    assert read_plugin_access("all") == "all"
    for closed in (None, "none", "sometimes", 1, "custom"):
        expected = "custom" if closed == "custom" else "none"
        assert read_plugin_access(closed) == expected
