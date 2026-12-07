"""Behavioral equivalence with the pinned shared tool surface."""

from __future__ import annotations

from typing import Any

from magirunes.experimental.liveshare.shared_tools import (
    RUN_CODE_NAME,
    SHARED_TOOL_PROFILES,
    describe_shared_tool,
    file_path_call,
    no_file_call,
    presented_files_call,
    search_path_call,
    shared_tool_call,
    shared_tool_names,
    shared_tool_profile,
)


def test_profiles_and_names() -> None:
    assert shared_tool_profile("read")["tier"] == "view"
    assert shared_tool_profile("write")["tier"] == "write"
    assert shared_tool_profile("missing") is None
    assert len(SHARED_TOOL_PROFILES) == 12
    view = shared_tool_names("view")
    write = shared_tool_names("write")
    assert "read" in view and "write" not in view
    assert "write" in write and "edit" in write
    assert RUN_CODE_NAME in view


def test_describe_unknown_and_no_effect() -> None:
    assert describe_shared_tool("missing", {}) == {
        "paths": None,
        "no_file_effect": False,
    }
    assert describe_shared_tool("todo_write", {"x": 1}) == {
        "paths": [],
        "no_file_effect": True,
    }
    assert describe_shared_tool("read", None) == {
        "paths": None,
        "no_file_effect": False,
    }


def test_describe_file_paths() -> None:
    assert describe_shared_tool("read", {"file_path": "a"}) == {
        "paths": ["a"],
        "no_file_effect": False,
    }
    assert describe_shared_tool("read", {"file_path": ""}) == {
        "paths": None,
        "no_file_effect": False,
    }


def test_describe_search_paths() -> None:
    assert describe_shared_tool("glob", {}) == {
        "paths": [],
        "no_file_effect": False,
    }
    assert describe_shared_tool("glob", {"path": "a"}) == {
        "paths": ["a"],
        "no_file_effect": False,
    }
    assert describe_shared_tool("glob", {"path": ""}) == {
        "paths": None,
        "no_file_effect": False,
    }


def test_describe_presented_files() -> None:
    assert describe_shared_tool(
        "present", {"files": [{"path": "a"}, {"path": "b"}]}
    ) == {"paths": ["a", "b"], "no_file_effect": False}
    assert describe_shared_tool("present", {}) == {
        "paths": None,
        "no_file_effect": False,
    }
    assert describe_shared_tool("present", {"files": ["a"]}) == {
        "paths": None,
        "no_file_effect": False,
    }
    assert describe_shared_tool("present", {"files": [{"path": ""}]}) == {
        "paths": None,
        "no_file_effect": False,
    }


def test_rewrites() -> None:
    call = file_path_call({"file_path": "a", "x": 1})
    assert call is not None
    assert call["rewrite"](["canon"]) == {"file_path": "canon", "x": 1}

    call = search_path_call({})
    assert call is not None
    assert call["rewrite"](["canon"]) == {"path": "canon"}

    call = search_path_call({"path": "a", "x": 1})
    assert call is not None
    assert call["rewrite"](["canon"]) == {"path": "canon", "x": 1}

    call = presented_files_call(
        {"files": [{"path": "a", "x": 1}, {"path": "b"}], "y": 2}
    )
    assert call is not None
    assert call["rewrite"](["A", "B"]) == {
        "files": [{"path": "A", "x": 1}, {"path": "B"}],
        "y": 2,
    }

    assert no_file_call({"a": 1})["rewrite"]([]) == {"a": 1}


def test_call_routing() -> None:
    assert shared_tool_call({"name": "read"}, {"file_path": "a"})["paths"] == ["a"]
    assert shared_tool_call({"name": "read_image"}, {"file_path": "a"})["paths"] == [
        "a"
    ]
    assert shared_tool_call({"name": "glob"}, {})["paths"] == []
    assert shared_tool_call({"name": "grep"}, {})["paths"] == []
    assert shared_tool_call({"name": "present"}, {"files": []})["paths"] == []
    assert shared_tool_call({"name": "edit"}, {"file_path": "a"})["paths"] == ["a"]
    assert shared_tool_call({"name": "write"}, {"file_path": "a"})["paths"] == ["a"]
    assert shared_tool_call({"name": "todo_write"}, {})["paths"] == []
    assert shared_tool_call({"name": "read"}, None) is None


def test_shared_tool_names_tier_boundary() -> None:
    # The tier is the highest admitted, not an exact match.
    view = shared_tool_names("view")
    write = shared_tool_names("write")
    assert set(view).issubset(set(write))
    assert len(write) == len(SHARED_TOOL_PROFILES)


def test_describe_shared_tool_call_types() -> None:
    described: dict[str, Any] = describe_shared_tool(
        "web_fetch", {"url": "https://example.test"}
    )
    assert described == {"paths": [], "no_file_effect": True}
